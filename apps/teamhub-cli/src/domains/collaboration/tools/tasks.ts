import { z } from "zod";
import { teamHubIdSchema } from "../message-segments.js";
import { codePointString } from "./creation-schemas.js";

const MAX_TASK_MESSAGE_CODE_POINTS = 20_000;

const taskId = () =>
  teamHubIdSchema.describe("A Task this Room's Meta delegated.");
const timestamp = (description: string) =>
  z.string().describe(`${description} (RFC 3339).`);
const taskName = () => z.string().describe("Short Task title.");
const taskStatus = () =>
  z
    .enum(["running", "waiting_for_approval", "idle", "failed", "canceled"])
    .describe(
      "None is terminal: task send wakes every state except running, where it queues.",
    );
const reason = () =>
  z
    .string()
    .describe("Why the Task failed (an error code) or was canceled (stopped).");
const schedulingScore = (description: string) =>
  z.number().min(0).max(100).describe(description);
const taskSchedulingSchema = z
  .object({
    base_priority: schedulingScore("Base scheduling priority."),
    importance: schedulingScore("Task importance.").optional(),
    urgency: schedulingScore("Task urgency.").optional(),
    event_impact: schedulingScore("Impact of the scheduling event.").optional(),
    dependency_impact: schedulingScore("Impact on dependent work.").optional(),
    deadline: timestamp("Requested completion deadline").optional(),
    override_priority: schedulingScore(
      "Explicit manual priority override.",
    ).optional(),
    override_expires_at: timestamp(
      "When the manual override expires",
    ).optional(),
    reason: z.string().describe("Reason for the scheduling policy."),
    updated_at: timestamp("When the scheduling policy was saved").optional(),
  })
  .strict()
  .describe(
    "Persisted scheduling intent; this is not a Runtime execution event.",
  );

const taskSummarySchema = z
  .object({
    task_id: taskId(),
    name: taskName(),
    status: taskStatus(),
    reason: reason().optional(),
    created_at: timestamp("When the Task was created"),
    updated_at: timestamp("When the Task last changed"),
  })
  .strict()
  .describe("One Task this Room delegated.");

const taskDetailSchema = z
  .object({
    task_id: taskId(),
    name: taskName(),
    version: z
      .number()
      .int()
      .min(1)
      .optional()
      .describe("Current Task version; pass this value to task schedule."),
    scheduling: taskSchedulingSchema.optional(),
    status: taskStatus(),
    reason: reason().optional(),
    origin_room_id: teamHubIdSchema.describe("The Room that delegated it."),
    work_room_id: z
      .string()
      .describe("The Task's execution Room; read-only for Humans."),
    created_at: timestamp("When the Task was created"),
    status_since: timestamp("When the Task entered its current state"),
    recent_activity: z
      .array(
        z
          .object({
            at: timestamp("When it happened"),
            kind: z
              .string()
              .describe(
                "started, message, approval_result, or the state the Task entered.",
              ),
            summary: z.string().describe("Short description."),
          })
          .strict()
          .describe("One state change or input."),
      )
      .max(5)
      .describe("The latest state changes and inputs, newest first."),
    pending_approvals: z
      .array(
        z
          .object({
            kind: z
              .enum(["permission", "connector"])
              .describe("Tool permission or connector write confirmation."),
            id: z.string().describe("The approval card's interaction ID."),
            title: z.string().describe("What the card asks to approve."),
            created_at: timestamp("When the card was posted"),
            expires_at: timestamp("When the card expires").optional(),
          })
          .strict()
          .describe("One approval card in the Room."),
      )
      .describe("Approval cards the AlterEgo is waiting on."),
    last_report: z
      .object({
        at: timestamp("When the report arrived"),
        body: z.string().describe("Report text."),
      })
      .strict()
      .optional()
      .describe("The latest report, truncated to 4000 characters."),
    queued_message_count: z
      .number()
      .int()
      .min(0)
      .describe("Messages waiting behind the running turn."),
  })
  .strict()
  .describe("One Task's current state.");

export const checkTaskSchema = {
  input: z
    .object({ task_id: taskId().optional() })
    .strict()
    .describe(
      "Show one Task, or without task_id list the Tasks this Room delegated.",
    ),
  output: z
    .object({
      task: taskDetailSchema.optional(),
      tasks: z
        .array(taskSummarySchema)
        .max(50)
        .optional()
        .describe("This Room's Tasks, newest first."),
    })
    .strict()
    .describe("One Task's detail, or this Room's Tasks."),
};

export const sendTaskSchema = {
  input: z
    .object({
      task_id: taskId(),
      message: z
        .string()
        .refine((value) => value.trim().length > 0, "String must not be blank.")
        .refine(
          (value) => [...value].length <= MAX_TASK_MESSAGE_CODE_POINTS,
          `String must contain at most ${MAX_TASK_MESSAGE_CODE_POINTS} Unicode characters.`,
        )
        .meta({
          description: "Plain-text instruction for the Task's AlterEgo.",
          minLength: 1,
          maxLength: MAX_TASK_MESSAGE_CODE_POINTS,
        }),
      steer: z
        .boolean()
        .optional()
        .describe(
          "Join the running turn instead of queuing as the next turn when possible.",
        ),
    })
    .strict()
    .describe("Continue, correct, or wake a Task."),
  output: z
    .object({
      accepted: z.literal(true).describe("TeamHub accepted the message."),
      task_id: taskId(),
      status: z.literal("running").describe("The Task is running."),
      delivery: z
        .enum(["started", "queued", "steered"])
        .describe(
          "started woke the Task; queued runs after the current turn; steered was requested into the current turn.",
        ),
      duplicate_request: z
        .boolean()
        .describe("True only when TeamHub recovered a prior committed call."),
    })
    .strict()
    .describe("Task message receipt."),
};

export const stopTaskSchema = {
  input: z
    .object({ task_id: taskId() })
    .strict()
    .describe("Cancel a Task's current turn; its work is kept."),
  output: z
    .object({
      accepted: z.literal(true).describe("TeamHub stopped the Task."),
      task_id: taskId(),
      status: z.literal("canceled").describe("The Task is canceled."),
      duplicate_request: z
        .boolean()
        .describe("True only when TeamHub recovered a prior committed call."),
    })
    .strict()
    .describe("Task stop receipt."),
};

export const scheduleTaskSchema = {
  input: z
    .object({
      task_id: taskId(),
      expected_version: z
        .number()
        .int()
        .min(1)
        .describe(
          "Version captured by task check before this scheduling instruction.",
        ),
      priority: schedulingScore(
        "Base priority requested by the current Human instruction; active manual overrides must be changed by the Human.",
      ),
      reason: codePointString({ max: 1000, nonBlank: true }).describe(
        "Why the Human requested this change.",
      ),
      deadline: z.iso
        .datetime({ offset: true })
        .optional()
        .describe(
          "New deadline with an explicit RFC 3339 timezone; omit to preserve it.",
        ),
      clear_deadline: z
        .boolean()
        .optional()
        .describe(
          "Explicitly remove the deadline; cannot be combined with deadline.",
        ),
    })
    .strict()
    .refine((value) => !(value.deadline && value.clear_deadline), {
      path: ["deadline"],
      message: "Give either deadline or clear_deadline.",
    })
    .describe(
      "Adjust an existing delegated Task only for an explicit Human scheduling instruction; TeamHub enforces authorization.",
    ),
  output: z
    .object({
      accepted: z
        .literal(true)
        .describe("TeamHub committed the scheduling change."),
      task_id: taskId(),
      version: z
        .number()
        .int()
        .min(1)
        .describe("Task version after the scheduling change."),
      priority: schedulingScore("Committed automatic base priority."),
      duplicate_request: z
        .boolean()
        .describe("True when TeamHub recovered a prior committed call."),
      source_message_id: teamHubIdSchema.describe(
        "Human source message verified by TeamHub.",
      ),
    })
    .strict()
    .describe(
      "Scheduling write receipt; does not assert Runtime preemption or completion.",
    ),
};
