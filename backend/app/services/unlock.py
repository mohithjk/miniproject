"""Node unlock service, dependency cascade progression, and completion decision scoring."""
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Edge, Event, Member, Node, Project, User
from app.schemas import EdgeSchema, MemberSummarySchema, NodeSchema, ProgressSchema, TreeResponse
from app.services.notify import notify_role_unlocked


def calculate_completion_score(
    pr_merged: bool = False,
    ci_passed: bool = False,
    expected_files_exist: bool = False,
    verdict: str = "not_done",
    judge_confidence: float = 1.0,
) -> float:
    """
    Calculate completion score according to Core Rule 4:
    score = 0.5 (if PR merged) + 0.2 (if CI passed) + 0.15 (if expected files exist) + 0.15*confidence (if verdict done)
    """
    score = 0.0
    if pr_merged:
        score += settings.SCORE_PR_MERGED
    if ci_passed:
        score += settings.SCORE_CI_PASSED
    if expected_files_exist:
        score += settings.SCORE_FILES_EXIST
    if verdict == "done":
        score += settings.SCORE_JUDGE_WEIGHT * float(judge_confidence)
    return round(score, 4)


def decide_completion_action(score: float) -> str:
    """
    Map score to completion decision:
    - >= 0.8: 'auto_complete'
    - 0.5 to 0.8: 'ask_confirm'
    - < 0.5: 'in_progress'
    """
    if score >= settings.AUTO_COMPLETE_THRESHOLD:
        return "auto_complete"
    elif score >= settings.CONFIRM_THRESHOLD:
        return "ask_confirm"
    return "in_progress"


async def unlock_node(node_id: int, db: AsyncSession) -> dict[str, Any]:
    """
    Execute node completion in ONE atomic transaction:
    1. Idempotency: If node is already done, return early.
    2. Mark node 'done' with done_at timestamp.
    3. Make all its incoming edges 'solid'.
    4. For each child node: if ALL parents are done, set child to 'ready', make its
       incoming edges 'dotted', and notify the role owner.
    5. Log events.
    6. If all project nodes are done, mark project status 'completed'.
    """
    node = await db.get(Node, node_id)
    if not node:
        raise ValueError(f"Node with id {node_id} not found")

    # 1. Idempotent check
    if node.status == "done":
        return {
            "status": "already_done",
            "node_id": node.id,
            "node_key": node.key,
            "unlocked_children": [],
            "project_completed": False,
        }

    # 2. Mark node done
    node.status = "done"
    node.done_at = datetime.now(timezone.utc)

    # 3. Make all incoming edges solid
    incoming_stmt = select(Edge).where(Edge.to_node == node.id)
    incoming_edges = (await db.execute(incoming_stmt)).scalars().all()
    for in_edge in incoming_edges:
        in_edge.state = "solid"

    # 4. Log node_done event
    db.add(
        Event(
            project_id=node.project_id,
            type="node_done",
            payload={"node_id": node.id, "node_key": node.key, "role": node.role},
        )
    )

    # 5. Check child nodes (targets of outgoing edges)
    outgoing_stmt = select(Edge).where(Edge.from_node == node.id)
    outgoing_edges = (await db.execute(outgoing_stmt)).scalars().all()

    unlocked_children: list[str] = []

    for out_edge in outgoing_edges:
        child_id = out_edge.to_node
        child = await db.get(Node, child_id)
        if not child or child.status == "done":
            continue

        # Check if ALL parents of child are now 'done'
        child_incoming_stmt = select(Edge).where(Edge.to_node == child.id)
        child_incoming_edges = (await db.execute(child_incoming_stmt)).scalars().all()
        parent_ids = [e.from_node for e in child_incoming_edges]

        parents_stmt = select(Node).where(Node.id.in_(parent_ids))
        parents = (await db.execute(parents_stmt)).scalars().all()

        all_parents_done = all(p.status == "done" for p in parents)
        if all_parents_done:
            # Unlock child: set to ready
            if child.status == "locked":
                child.status = "ready"

            # Auto-assign owner if unique member with this role
            role_members_stmt = select(Member).where(
                Member.project_id == node.project_id,
                Member.role == child.role,
            )
            role_members = (await db.execute(role_members_stmt)).scalars().all()
            if len(role_members) == 1:
                child.owner_id = role_members[0].user_id
            else:
                child.owner_id = None

            # Make incoming edges to child dotted
            for e in child_incoming_edges:
                e.state = "dotted"

            # Notify role owner
            await notify_role_unlocked(
                db=db,
                project_id=node.project_id,
                role=child.role,
                node_id=child.id,
                node_key=child.key,
                node_title=child.title,
            )

            # Log node_unlocked event
            db.add(
                Event(
                    project_id=node.project_id,
                    type="node_unlocked",
                    payload={"node_id": child.id, "node_key": child.key, "role": child.role},
                )
            )
            unlocked_children.append(child.key)

    # 6. Check if entire project is completed
    incomplete_stmt = select(Node).where(
        Node.project_id == node.project_id,
        Node.status != "done",
    )
    incomplete_nodes = (await db.execute(incomplete_stmt)).scalars().all()
    project_completed = len(incomplete_nodes) == 0

    if project_completed:
        proj = await db.get(Project, node.project_id)
        if proj and proj.status != "completed":
            proj.status = "completed"
            db.add(
                Event(
                    project_id=node.project_id,
                    type="project_completed",
                    payload={"completed_at": datetime.now(timezone.utc).isoformat()},
                )
            )

    await db.commit()

    return {
        "status": "done",
        "node_id": node.id,
        "node_key": node.key,
        "unlocked_children": unlocked_children,
        "project_completed": project_completed,
    }


async def _resolve_unique_role_owner(project_id: int, role: str, db: AsyncSession) -> Optional[int]:
    """Return user_id when exactly one project member holds the given role."""
    stmt = select(Member).where(Member.project_id == project_id, Member.role == role)
    role_members = (await db.execute(stmt)).scalars().all()
    if len(role_members) == 1:
        return role_members[0].user_id
    return None


async def _pick_role_owner(project_id: int, role: str, db: AsyncSession) -> Optional[int]:
    """
    Assign a role owner for incremental flowchart tasks:
    - If one member holds the role, assign them.
    - If multiple members share the role, assign the one with the fewest active tasks.
    """
    stmt = select(Member).where(Member.project_id == project_id, Member.role == role).order_by(Member.id.asc())
    role_members = (await db.execute(stmt)).scalars().all()
    if not role_members:
        return None
    if len(role_members) == 1:
        return role_members[0].user_id

    candidate_ids = [m.user_id for m in role_members]
    active_nodes = (
        await db.execute(
            select(Node.owner_id).where(
                Node.project_id == project_id,
                Node.status.in_(["ready", "in_progress"]),
                Node.owner_id.in_(candidate_ids),
            )
        )
    ).scalars().all()
    counts = {uid: 0 for uid in candidate_ids}
    for uid in active_nodes:
        if uid in counts:
            counts[uid] += 1
    return min(candidate_ids, key=lambda uid: counts[uid])


async def _project_available_roles(project: Project, db: AsyncSession) -> list[str]:
    """Collect active member roles, falling back to confirmed/suggested understanding roles."""
    members = (
        await db.execute(select(Member).where(Member.project_id == project.id))
    ).scalars().all()
    roles: list[str] = []
    for member in members:
        if member.role and member.role not in roles:
            roles.append(member.role)

    understanding = project.project_understanding or {}
    for key in ("confirmed_roles", "suggested_roles"):
        for role in understanding.get(key) or []:
            if isinstance(role, str) and role not in roles:
                roles.append(role)
    return roles or ["backend", "frontend"]


def _unique_node_key(desired: str, existing_keys: set[str]) -> str:
    """Ensure node key is unique within the project."""
    base = (desired or "node").strip()[:45] or "node"
    candidate = base
    suffix = 2
    while candidate in existing_keys:
        candidate = f"{base[:40]}_{suffix}"
        suffix += 1
    existing_keys.add(candidate)
    return candidate


async def serialize_nodes_with_owners(nodes: list[Node], db: AsyncSession) -> list[NodeSchema]:
    """Serialize Node ORM rows with resolved owner_username in a single batched User query."""
    owner_ids = {n.owner_id for n in nodes if n.owner_id is not None}
    usernames: dict[int, str] = {}
    if owner_ids:
        user_rows = (await db.execute(select(User).where(User.id.in_(owner_ids)))).scalars().all()
        usernames = {u.id: u.username for u in user_rows}

    serialized: list[NodeSchema] = []
    for node in nodes:
        schema = NodeSchema.model_validate(node)
        if node.owner_id is not None:
            schema.owner_username = usernames.get(node.owner_id)
        serialized.append(schema)
    return serialized


async def get_project_member_summaries(project_id: int, db: AsyncSession) -> list[MemberSummarySchema]:
    """Return safe member roster (user_id, username, role, avatar_url) for a project."""
    rows = (
        await db.execute(
            select(Member, User)
            .join(User, Member.user_id == User.id)
            .where(Member.project_id == project_id)
            .order_by(Member.id.asc())
        )
    ).all()
    return [
        MemberSummarySchema(
            user_id=user.id,
            username=user.username,
            role=member.role,
            avatar_url=user.avatar_url,
        )
        for member, user in rows
    ]


async def build_tree_response(project_id: int, db: AsyncSession) -> TreeResponse:
    """Construct full TreeResponse for a project from persisted nodes and edges."""
    nodes = (
        await db.execute(select(Node).where(Node.project_id == project_id).order_by(Node.id.asc()))
    ).scalars().all()
    edges = (
        await db.execute(select(Edge).where(Edge.project_id == project_id).order_by(Edge.id.asc()))
    ).scalars().all()

    total_nodes = sum(1 for n in nodes if n.status != "archived")
    done_nodes = sum(1 for n in nodes if n.status == "done")
    percentage = round((done_nodes / total_nodes) * 100, 1) if total_nodes > 0 else 0.0
    last_event_id = (
        await db.execute(select(func.max(Event.id)).where(Event.project_id == project_id))
    ).scalar() or 0

    return TreeResponse(
        project_id=project_id,
        nodes=await serialize_nodes_with_owners(list(nodes), db),
        edges=[EdgeSchema.model_validate(e) for e in edges],
        progress=ProgressSchema(done=done_nodes, total=total_nodes, percentage=percentage),
        last_event_id=last_event_id,
    )


async def initialize_first_node(project: Project, db: AsyncSession) -> Node:
    """Create ONLY the single starting 'ready' node after understanding confirmation."""
    from ai import ai_interface

    existing = (
        await db.execute(select(Node).where(Node.project_id == project.id).order_by(Node.id.asc()))
    ).scalars().all()
    if existing:
        return existing[0]

    understanding = project.project_understanding or {
        "summary": project.readme_text or f"{project.repo_owner}/{project.repo_name}",
        "already_built": [],
        "remaining_goals": [],
        "suggested_roles": ["backend", "frontend"],
    }
    available_roles = await _project_available_roles(project, db)

    ai_res = await ai_interface.generate_next_nodes(
        project_understanding=understanding,
        completed_nodes=[],
        active_nodes=[],
        available_roles=available_roles,
        max_nodes=1,
    )
    first_spec = ai_res["nodes"][0]
    role = str(first_spec["role"])
    owner_id = await _pick_role_owner(project.id, role, db)
    if owner_id is None:
        owner_id = project.owner_id

    initial_node = Node(
        project_id=project.id,
        key=first_spec["key"],
        title=first_spec["title"],
        description=first_spec.get("description", ""),
        role=role,
        done_criteria=first_spec.get("done_criteria", ""),
        path_hints=first_spec.get("path_hints", []),
        status="ready",
        parent_node_id=None,
        owner_id=owner_id,
    )
    db.add(initial_node)
    await db.flush()

    await notify_role_unlocked(
        db=db,
        project_id=project.id,
        role=initial_node.role,
        node_id=initial_node.id,
        node_key=initial_node.key,
        node_title=initial_node.title,
    )
    db.add(
        Event(
            project_id=project.id,
            type="node_unlocked",
            payload={"node_id": initial_node.id, "node_key": initial_node.key, "role": initial_node.role},
        )
    )
    await db.commit()
    await db.refresh(initial_node)
    return initial_node


async def advance_node_incremental(
    node_id: int,
    db: AsyncSession,
    latest_diff: Optional[str] = None,
) -> dict[str, Any]:
    """
    Complete a node (marking it done and incoming edges solid), then ask AI
    for the next 1-2 immediate ready nodes and connect them with dotted edges.
    """
    from ai import ai_interface

    node = await db.get(Node, node_id)
    if not node:
        raise ValueError(f"Node with id {node_id} not found")
    project = await db.get(Project, node.project_id)
    if not project:
        raise ValueError(f"Project with id {node.project_id} not found")

    if node.status != "done":
        node.status = "done"
        node.done_at = datetime.now(timezone.utc)
        incoming_edges = (
            await db.execute(select(Edge).where(Edge.to_node == node.id))
        ).scalars().all()
        for in_edge in incoming_edges:
            in_edge.state = "solid"
        db.add(
            Event(
                project_id=project.id,
                type="node_done",
                payload={"node_id": node.id, "node_key": node.key, "role": node.role},
            )
        )
        await db.flush()

    all_nodes = (
        await db.execute(select(Node).where(Node.project_id == project.id).order_by(Node.id.asc()))
    ).scalars().all()
    key_to_node = {n.key: n for n in all_nodes}
    existing_keys = set(key_to_node.keys())

    completed_nodes = [
        {
            "key": n.key,
            "title": n.title,
            "role": n.role,
            "done_criteria": n.done_criteria,
        }
        for n in all_nodes
        if n.status == "done"
    ]
    active_nodes = [
        {
            "key": n.key,
            "title": n.title,
            "role": n.role,
            "status": n.status,
        }
        for n in all_nodes
        if n.status in {"ready", "in_progress"}
    ]
    available_roles = await _project_available_roles(project, db)
    understanding = project.project_understanding or {
        "summary": project.readme_text or f"{project.repo_owner}/{project.repo_name}",
        "already_built": [],
        "remaining_goals": [],
        "suggested_roles": available_roles,
    }

    ai_res = await ai_interface.generate_next_nodes(
        project_understanding=understanding,
        completed_nodes=completed_nodes,
        active_nodes=active_nodes,
        available_roles=available_roles,
        latest_diff=latest_diff,
        max_nodes=2,
    )

    created_nodes: list[Node] = []
    created_edges: list[Edge] = []

    for spec in ai_res.get("nodes", []):
        node_key = _unique_node_key(spec["key"], existing_keys)
        role = str(spec["role"])
        owner_id = await _pick_role_owner(project.id, role, db)
        new_node = Node(
            project_id=project.id,
            key=node_key,
            title=spec["title"],
            description=spec.get("description", ""),
            role=role,
            done_criteria=spec.get("done_criteria", ""),
            path_hints=spec.get("path_hints", []),
            status="ready",
            parent_node_id=node.id,
            owner_id=owner_id,
        )
        db.add(new_node)
        await db.flush()
        created_nodes.append(new_node)
        key_to_node[node_key] = new_node

        dep_keys = spec.get("depends_on_keys") or [node.key]
        parent_ids_added: set[int] = set()
        for dep_key in dep_keys:
            parent_node = key_to_node.get(dep_key) or node
            if parent_node.id == new_node.id or parent_node.id in parent_ids_added:
                continue
            parent_ids_added.add(parent_node.id)
            edge = Edge(
                project_id=project.id,
                from_node=parent_node.id,
                to_node=new_node.id,
                state="dotted",
            )
            db.add(edge)
            await db.flush()
            created_edges.append(edge)

        await notify_role_unlocked(
            db=db,
            project_id=project.id,
            role=new_node.role,
            node_id=new_node.id,
            node_key=new_node.key,
            node_title=new_node.title,
        )
        db.add(
            Event(
                project_id=project.id,
                type="node_unlocked",
                payload={"node_id": new_node.id, "node_key": new_node.key, "role": new_node.role},
            )
        )

    remaining_open = [n for n in (*all_nodes, *created_nodes) if n.status not in {"done", "archived"}]
    project_complete = bool(ai_res.get("project_complete")) and len(remaining_open) == 0
    if project_complete and project.status != "completed":
        project.status = "completed"
        db.add(
            Event(
                project_id=project.id,
                type="project_completed",
                payload={"completed_at": datetime.now(timezone.utc).isoformat()},
            )
        )

    await db.commit()
    for n in created_nodes:
        await db.refresh(n)
    for e in created_edges:
        await db.refresh(e)
    await db.refresh(node)

    return {
        "completed_node": node,
        "new_nodes": created_nodes,
        "new_edges": created_edges,
        "project_complete": project_complete,
    }


async def execute_project_pivot(
    project: Project,
    change_summary: str,
    db: AsyncSession,
) -> dict[str, Any]:
    """
    Archive active pre-pivot tasks, insert a circular pivot checkpoint node linked
    to the latest done node, revise project_understanding, and generate the first
    new ready task node branching from the pivot node.
    """
    from ai import ai_interface

    all_nodes = (
        await db.execute(select(Node).where(Node.project_id == project.id).order_by(Node.id.asc()))
    ).scalars().all()
    existing_keys = {n.key for n in all_nodes}

    # 1. Archive unfinished ready/in_progress task nodes
    for existing_node in all_nodes:
        if existing_node.node_type == "task" and existing_node.status in {"ready", "in_progress"}:
            existing_node.status = "archived"

    # 2. Find most recently completed node to anchor the circular pivot checkpoint
    done_nodes = [n for n in all_nodes if n.status == "done"]
    parent_done = max(
        done_nodes,
        key=lambda n: (n.done_at.isoformat() if n.done_at else "", n.id),
    ) if done_nodes else None

    completed_payload = [
        {
            "key": n.key,
            "title": n.title,
            "role": n.role,
            "done_criteria": n.done_criteria,
            "node_type": n.node_type,
        }
        for n in done_nodes
    ]
    previous_understanding = project.project_understanding or {
        "summary": project.readme_text or f"{project.repo_owner}/{project.repo_name}",
        "already_built": [],
        "remaining_goals": [],
        "suggested_roles": await _project_available_roles(project, db),
    }

    revised = await ai_interface.revise_project_understanding(
        previous_understanding=previous_understanding,
        change_summary=change_summary,
        completed_nodes=completed_payload,
        readme=project.readme_text or "",
    )
    if isinstance(previous_understanding.get("confirmed_roles"), list):
        revised["confirmed_roles"] = previous_understanding["confirmed_roles"]

    # 3. Create the circular pivot checkpoint node (status='done', node_type='pivot')
    pivot_key = _unique_node_key(f"pivot_{len(all_nodes) + 1}", existing_keys)
    pivot_role = str((revised.get("suggested_roles") or ["backend"])[0])
    pivot_node = Node(
        project_id=project.id,
        key=pivot_key,
        title=revised.get("pivot_title") or "Idea Updated",
        description=change_summary,
        role=pivot_role,
        done_criteria=f"Confirmed direction shift: {change_summary}",
        path_hints=[],
        node_type="pivot",
        status="done",
        parent_node_id=parent_done.id if parent_done else None,
        owner_id=project.owner_id,
        done_at=datetime.now(timezone.utc),
    )
    db.add(pivot_node)
    await db.flush()

    if parent_done is not None:
        db.add(
            Edge(
                project_id=project.id,
                from_node=parent_done.id,
                to_node=pivot_node.id,
                state="solid",
            )
        )

    # 4. Update project understanding and clear pending prompt
    project.project_understanding = revised
    project.understanding_confirmed = True
    project.pending_pivot_prompt = None
    project.plan_status = "approved"
    project.status = "active"
    await db.flush()

    # 5. Generate first new ready task branching from the circular pivot node
    available_roles = await _project_available_roles(project, db)
    next_res = await ai_interface.generate_next_nodes(
        project_understanding=revised,
        completed_nodes=[
            *completed_payload,
            {
                "key": pivot_node.key,
                "title": pivot_node.title,
                "role": pivot_node.role,
                "node_type": "pivot",
                "done_criteria": pivot_node.done_criteria,
            },
        ],
        active_nodes=[],
        available_roles=available_roles,
        latest_diff=change_summary,
        max_nodes=1,
        anchor_node_key=pivot_node.key,
    )

    first_spec = next_res["nodes"][0]
    new_key = _unique_node_key(first_spec["key"], existing_keys)
    new_role = str(first_spec["role"])
    owner_id = await _resolve_unique_role_owner(project.id, new_role, db)
    if owner_id is None:
        owner_id = project.owner_id

    initial_task_node = Node(
        project_id=project.id,
        key=new_key,
        title=first_spec["title"],
        description=first_spec.get("description", ""),
        role=new_role,
        done_criteria=first_spec.get("done_criteria", ""),
        path_hints=first_spec.get("path_hints", []),
        node_type="task",
        status="ready",
        parent_node_id=pivot_node.id,
        owner_id=owner_id,
    )
    db.add(initial_task_node)
    await db.flush()

    db.add(
        Edge(
            project_id=project.id,
            from_node=pivot_node.id,
            to_node=initial_task_node.id,
            state="dotted",
        )
    )

    await notify_role_unlocked(
        db=db,
        project_id=project.id,
        role=initial_task_node.role,
        node_id=initial_task_node.id,
        node_key=initial_task_node.key,
        node_title=initial_task_node.title,
    )
    db.add(
        Event(
            project_id=project.id,
            type="project_pivoted",
            payload={
                "pivot_node_id": pivot_node.id,
                "pivot_node_key": pivot_node.key,
                "pivot_title": pivot_node.title,
                "change_summary": change_summary,
                "new_node_id": initial_task_node.id,
                "new_node_key": initial_task_node.key,
            },
        )
    )

    await db.commit()
    await db.refresh(pivot_node)
    await db.refresh(initial_task_node)
    return {
        "pivot_node": pivot_node,
        "initial_task_node": initial_task_node,
        "understanding": revised,
    }
