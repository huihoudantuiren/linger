import { defineMessages } from "@/i18n/messages";

export const taskSchedulingMessages = defineMessages("taskScheduling", {
  history: "Scheduling history",
  title: "Task scheduling",
  score: "Priority (0–100)",
  deadline: "Deadline (local time)",
  reason: "Reason for this change",
  manual: "Keep this priority until I change it",
  save: "Save scheduling",
  saved: "Scheduling saved",
  policy:
    "Automatic scheduling uses this score as the base priority. A manual priority stays fixed until you change it.",
  noDeadline: "No deadline",
});
