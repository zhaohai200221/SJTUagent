// 审批与定时任务属于低频管理操作，由左栏入口打开对话框，不占用常驻主布局。
import { useState, type FormEvent } from "react";
import {
  Badge,
  Button,
  Dialog,
  IconButton,
  SegmentedControl,
  Select,
  TextArea,
  TextField,
} from "@radix-ui/themes";
import { CaretDown } from "@phosphor-icons/react/CaretDown";
import { Check } from "@phosphor-icons/react/Check";
import { Trash } from "@phosphor-icons/react/Trash";
import { X } from "@phosphor-icons/react/X";
import { formatDate, prettyJson } from "../format";
import type { ScheduledTask } from "../types";
import type { AgentWorkspaceModel } from "../useAgentWorkspace";

type ManagedDialogProps = {
  model: AgentWorkspaceModel;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

type ScheduleMode = "delay" | "repeat" | "at";
type DurationUnit = "seconds" | "minutes" | "hours";

const DURATION_SECONDS: Record<DurationUnit, number> = {
  seconds: 1,
  minutes: 60,
  hours: 3600,
};

function localDateTimeValue(date: Date): string {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
}

function scheduleExpression(
  mode: ScheduleMode,
  amount: number,
  unit: DurationUnit,
  atTime: string,
): string {
  if (mode === "at") return new Date(atTime).toISOString();
  const seconds = amount * DURATION_SECONDS[unit];
  return `${mode === "delay" ? "in" : "every"} ${seconds}`;
}

export function ApprovalsDialog({ model, open, onOpenChange }: ManagedDialogProps) {
  const approvals =
    model.snapshot?.approvals.filter((item) => item.status === "pending") ?? [];

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Content className="management-dialog" maxWidth="600px">
        <ManagementDialogHeader
          title="Approvals"
          description="Review tool actions that need your permission before they run."
        />
        <div className="management-dialog-body">
          {approvals.length ? (
            <div className="data-list">
              {approvals.map((approval) => (
                <div className="data-row approval-row" key={approval.approvalId}>
                  <div className="data-row-title">
                    <strong>{approval.tool}</strong>
                    <Badge color="amber" variant="soft">Pending</Badge>
                  </div>
                  <span className="mono-meta">
                    {approval.approvalId} / session {approval.sessionId}
                  </span>
                  <pre>{prettyJson(approval.arguments)}</pre>
                  <div className="row-actions">
                    <Button
                      size="2"
                      onClick={() => void model.approve(approval.approvalId)}
                      loading={model.pendingAction === "approval"}
                    >
                      <Check /> Approve
                    </Button>
                    <Button
                      size="2"
                      variant="soft"
                      color="red"
                      onClick={() => void model.deny(approval.approvalId)}
                      disabled={model.pendingAction === "approval"}
                    >
                      <X /> Deny
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <DialogEmpty text="No actions are waiting for approval." />
          )}
        </div>
      </Dialog.Content>
    </Dialog.Root>
  );
}

export function ScheduledTasksDialog({ model, open, onOpenChange }: ManagedDialogProps) {
  const [mode, setMode] = useState<ScheduleMode>("delay");
  const [amount, setAmount] = useState("10");
  const [unit, setUnit] = useState<DurationUnit>("seconds");
  const [atTime, setAtTime] = useState(() =>
    localDateTimeValue(new Date(Date.now() + 30 * 60_000)),
  );
  const [content, setContent] = useState("");
  const tasks = model.snapshot?.tasks ?? [];
  const parsedAmount = Number(amount);
  const durationValid = Number.isInteger(parsedAmount) && parsedAmount > 0;
  const selectedTime = new Date(atTime);
  const timeValid =
    Boolean(atTime) &&
    !Number.isNaN(selectedTime.getTime()) &&
    selectedTime.getTime() > Date.now();
  const scheduleValid = mode === "at" ? timeValid : durationValid;
  const summary = mode === "at"
    ? timeValid
      ? `Runs once on ${selectedTime.toLocaleString()}`
      : "Choose a future date and time"
    : mode === "delay"
      ? `Runs once after ${amount || "0"} ${unit}`
      : `Runs every ${amount || "0"} ${unit}`;

  async function submitTask(event: FormEvent) {
    event.preventDefault();
    if (!scheduleValid || !content.trim()) return;
    const schedule = scheduleExpression(mode, parsedAmount, unit, atTime);
    await model.createTask(schedule, content.trim());
    setContent("");
  }

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Content className="management-dialog task-dialog" maxWidth="760px">
        <ManagementDialogHeader
          title="Scheduled tasks"
          description="Create instructions that run automatically at a future time."
        />
        <div className="management-dialog-body">
          <form className="task-create-form" onSubmit={(event) => void submitTask(event)}>
            <div className="schedule-builder">
              <span className="field-label">Schedule</span>
              <SegmentedControl.Root
                className="schedule-mode"
                value={mode}
                onValueChange={(value) => setMode(value as ScheduleMode)}
                size="1"
              >
                <SegmentedControl.Item value="delay">After</SegmentedControl.Item>
                <SegmentedControl.Item value="repeat">Repeat</SegmentedControl.Item>
                <SegmentedControl.Item value="at">At time</SegmentedControl.Item>
              </SegmentedControl.Root>
              {mode === "at" ? (
                <TextField.Root
                  id="task-at-time"
                  type="datetime-local"
                  value={atTime}
                  min={localDateTimeValue(new Date(Date.now() + 60_000))}
                  onChange={(event) => setAtTime(event.target.value)}
                  aria-label="Run date and time"
                />
              ) : (
                <div className="schedule-value-row">
                  <TextField.Root
                    id="task-duration"
                    type="number"
                    value={amount}
                    min="1"
                    step="1"
                    onChange={(event) => setAmount(event.target.value)}
                    aria-label={mode === "delay" ? "Delay amount" : "Repeat interval"}
                  />
                  <Select.Root
                    value={unit}
                    onValueChange={(value) => setUnit(value as DurationUnit)}
                  >
                    <Select.Trigger aria-label="Time unit" />
                    <Select.Content>
                      <Select.Item value="seconds">Seconds</Select.Item>
                      <Select.Item value="minutes">Minutes</Select.Item>
                      <Select.Item value="hours">Hours</Select.Item>
                    </Select.Content>
                  </Select.Root>
                </div>
              )}
              <span className={`schedule-summary ${scheduleValid ? "" : "invalid"}`}>
                {summary}
              </span>
            </div>
            <div>
              <label className="field-label" htmlFor="task-content">Instruction</label>
              <TextArea
                id="task-content"
                value={content}
                onChange={(event) => setContent(event.target.value)}
                placeholder="Describe the task"
                rows={3}
              />
            </div>
            <Button
              type="submit"
              disabled={!scheduleValid || !content.trim()}
              loading={model.pendingAction === "task-create"}
            >
              Create task
            </Button>
          </form>

          <div className="management-section-heading">
            <strong>Tasks</strong>
            <Badge color="gray" variant="soft" radius="full">{tasks.length}</Badge>
          </div>
          {tasks.length ? (
            <div className="data-list task-dialog-list">
              {tasks.map((task) => (
                <TaskRow
                  key={task.taskId}
                  task={task}
                  pendingAction={model.pendingAction}
                  onCancel={() => void model.cancelTask(task.taskId)}
                  onDelete={() => void model.deleteTask(task.taskId)}
                />
              ))}
            </div>
          ) : (
            <DialogEmpty text="No scheduled tasks." />
          )}
        </div>
      </Dialog.Content>
    </Dialog.Root>
  );
}

export function ManagementDialogHeader({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="management-dialog-header">
      <div>
        <Dialog.Title>{title}</Dialog.Title>
        <Dialog.Description size="2" color="gray">{description}</Dialog.Description>
      </div>
      <Dialog.Close>
        <IconButton variant="ghost" color="gray" aria-label={`Close ${title}`}>
          <X />
        </IconButton>
      </Dialog.Close>
    </div>
  );
}

function DialogEmpty({ text }: { text: string }) {
  return <p className="dialog-empty">{text}</p>;
}

function TaskRow({
  task,
  pendingAction,
  onCancel,
  onDelete,
}: {
  task: ScheduledTask;
  pendingAction: string | null;
  onCancel: () => void;
  onDelete: () => void;
}) {
  const canDelete = task.status === "done" || task.status === "cancelled";

  return (
    <div className="data-row task-row">
      <div className="data-row-title">
        <strong>{task.content}</strong>
        <Badge color={task.status === "scheduled" ? "jade" : "gray"} variant="soft">
          {task.status}
        </Badge>
      </div>
      <span className="mono-meta">{task.taskId}</span>
      <div className="task-meta">
        <span>Session: {task.sessionId}</span>
        <span>{task.kind}{task.intervalSeconds ? ` / every ${task.intervalSeconds}s` : ""}</span>
        <span>Next: {formatDate(task.nextRunAt)}</span>
      </div>
      {task.history.length > 0 && (
        <details className="run-history">
          <summary>{task.history.length} runs <CaretDown /></summary>
          {task.history.map((run, index) => (
            <div key={`${run.startedAt}-${index}`}>
              <strong>{run.status}</strong>
              <span>{formatDate(run.finishedAt || run.startedAt)}</span>
              {run.result && <p>{run.result}</p>}
            </div>
          ))}
        </details>
      )}
      {task.status === "scheduled" && (
        <Button
          size="1"
          variant="soft"
          color="red"
          onClick={onCancel}
          disabled={pendingAction !== null}
        >
          Cancel
        </Button>
      )}
      {canDelete && (
        <Button
          size="1"
          variant="soft"
          color="red"
          onClick={onDelete}
          disabled={pendingAction !== null}
        >
          <Trash /> Delete
        </Button>
      )}
    </div>
  );
}
