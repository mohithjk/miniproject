"use client";

import { motion } from "framer-motion";
import { Archive, Check, Clock, GitBranch, Lock, Sparkles } from "lucide-react";
import type { TreeNode } from "@/lib/types";

type NodeHoverCardProps = {
  task: TreeNode;
  unlockedBy: TreeNode[];
  waitingOn: TreeNode[];
  placement?: "top" | "bottom";
};

function formatRole(role: string) {
  switch (role) {
    case "frontend":
      return "Frontend";
    case "backend":
      return "Backend";
    case "ai_ml":
      return "AI / ML";
    case "security":
      return "Security";
    case "devops":
      return "DevOps";
    default:
      return role.replace("_", " ");
  }
}

function formatAssignee(task: TreeNode) {
  if (task.owner_username) {
    return `@${task.owner_username} (${formatRole(task.role)})`;
  }
  if (task.owner_id) {
    return `${formatRole(task.role)} owner (#${task.owner_id})`;
  }
  return `${formatRole(task.role)} team`;
}

export function NodeHoverCard({
  task,
  unlockedBy,
  waitingOn,
  placement = "top",
}: NodeHoverCardProps) {
  const assigneeLabel = formatAssignee(task);
  const workSummary = task.done_criteria || task.description || "Task deliverables verified.";

  return (
    <motion.div
      animate={{ opacity: 1, y: 0, scale: 1 }}
      aria-live="polite"
      className={`node-hover-card node-hover-card-${placement}`}
      exit={{ opacity: 0, y: placement === "top" ? -4 : 4, scale: 0.96 }}
      id={`hovercard-${task.id}`}
      initial={{ opacity: 0, y: placement === "top" ? 6 : -6, scale: 0.96 }}
      role="tooltip"
      transition={{ duration: 0.16, ease: "easeOut" }}
    >
      <div className="hover-accent-line" />

      {/* 0. CIRCULAR PIVOT CHECKPOINT */}
      {task.node_type === "pivot" ? (
        <div className="hover-card-content">
          <div className="hover-header">
            <span className="hover-badge hover-badge-pivot">
              <GitBranch aria-hidden="true" size={12} /> Idea Pivot
            </span>
            <span className="hover-key">{task.key.toUpperCase()}</span>
          </div>

          <div className="hover-section">
            <p className="hover-label">Direction updated:</p>
            <p className="hover-role-text">{task.title}</p>
          </div>

          <div className="hover-section">
            <p className="hover-label">Pivot summary:</p>
            <p className="hover-criteria-text">{task.description || workSummary}</p>
          </div>

          <p className="hover-hint">Click the circle to view updated understanding.</p>
        </div>
      ) : task.status === "archived" ? (
        <div className="hover-card-content">
          <div className="hover-header">
            <span className="hover-badge hover-badge-archived">
              <Archive aria-hidden="true" size={12} /> Archived
            </span>
            <span className="hover-key">{task.key.toUpperCase()}</span>
          </div>

          <div className="hover-section">
            <p className="hover-label">Status:</p>
            <p className="hover-subtext">Superseded when the project pivoted.</p>
          </div>

          <div className="hover-section">
            <p className="hover-label">Previous assignee:</p>
            <p className="hover-role-text">{assigneeLabel}</p>
          </div>
        </div>
      ) : null}

      {/* 1. LOCKED NODES */}
      {task.node_type !== "pivot" && task.status === "locked" && (
        <div className="hover-card-content">
          <div className="hover-header">
            <span className="hover-badge hover-badge-locked">
              <Lock aria-hidden="true" size={12} /> Locked
            </span>
            <span className="hover-key">{task.key.toUpperCase()}</span>
          </div>

          <div className="hover-section">
            <p className="hover-label">Waiting on:</p>
            {waitingOn.length > 0 ? (
              <ul className="hover-dependency-list">
                {waitingOn.map((dep) => (
                  <li key={dep.id} className="hover-dep-item">
                    <span className="hover-dep-title">
                      {dep.key.toUpperCase()} {dep.title}
                    </span>
                    <span className={`hover-status-pill hover-status-${dep.status}`}>
                      {dep.status.replace("_", " ")}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="hover-subtext">Waiting on preceding project tasks to complete.</p>
            )}
          </div>

          <p className="hover-note">Will unlock when all of these are done.</p>
          <p className="hover-footer-notify">
            Assigned: {assigneeLabel}
          </p>
        </div>
      )}

      {/* 2. READY NODES */}
      {task.node_type !== "pivot" && task.status === "ready" && (
        <div className="hover-card-content">
          <div className="hover-header">
            <span className="hover-badge hover-badge-ready">
              <Sparkles aria-hidden="true" size={12} /> Ready to start
            </span>
            <span className="hover-key">{task.key.toUpperCase()}</span>
          </div>

          <div className="hover-section">
            <p className="hover-label">Who is assigned:</p>
            <p className="hover-role-text">{assigneeLabel}</p>
          </div>

          <div className="hover-section">
            <p className="hover-label">What needs to be done:</p>
            <p className="hover-criteria-text">{workSummary}</p>
          </div>

          <div className="hover-section">
            <p className="hover-label">Unlocked by:</p>
            <p className="hover-unlocked-text">
              {unlockedBy.length > 0
                ? unlockedBy.map((n) => `${n.key.toUpperCase()} ${n.title}`).join(", ")
                : "Initial project kickoff"}
            </p>
          </div>

          <p className="hover-hint">Click the node for full details.</p>
        </div>
      )}

      {/* 3. IN PROGRESS NODES */}
      {task.node_type !== "pivot" && task.status === "in_progress" && (
        <div className="hover-card-content">
          <div className="hover-header">
            <span className="hover-badge hover-badge-progress">
              <Clock aria-hidden="true" size={12} /> In progress
            </span>
            <span className="hover-key">{task.key.toUpperCase()}</span>
          </div>

          <div className="hover-section">
            <p className="hover-label">Who is working on it:</p>
            <p className="hover-role-text">{assigneeLabel}</p>
          </div>

          <div className="hover-section">
            <p className="hover-label">What they are building:</p>
            <p className="hover-criteria-text">{task.description || workSummary}</p>
          </div>

          <p className="hover-hint">Click to view commits and AI checks.</p>
        </div>
      )}

      {/* 4. DONE NODES */}
      {task.node_type !== "pivot" && task.status === "done" && (
        <div className="hover-card-content">
          <div className="hover-header">
            <span className="hover-badge hover-badge-done">
              <Check aria-hidden="true" size={12} /> Done
            </span>
            <span className="hover-key">{task.key.toUpperCase()}</span>
          </div>

          <div className="hover-section">
            <p className="hover-label">Completed by:</p>
            <p className="hover-role-text">{assigneeLabel}</p>
          </div>

          <div className="hover-section">
            <p className="hover-label">What has been done:</p>
            <p className="hover-criteria-text">{workSummary}</p>
          </div>

          <p className="hover-hint">Click to inspect verification report.</p>
        </div>
      )}
    </motion.div>
  );
}
