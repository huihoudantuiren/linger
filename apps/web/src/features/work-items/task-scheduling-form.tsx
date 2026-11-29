import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { createTeamHubIdempotencyKey } from "@/features/teamhub/teamhub-client";
import { idempotencyHeader, teamHubData } from "@/features/teamhub/teamhub-api";
import { useTeamHubRuntime } from "@/features/teamhub/teamhub-runtime";
import type { TeamHubWorkItem } from "@/features/teamhub/teamhub-types";
import { useTranslation } from "@/i18n/use-translation";
import { formatLocale } from "@/i18n/language";
import { taskSchedulingMessages as m } from "./task-scheduling.messages";

interface TaskSchedulingFormProps {
  item: TeamHubWorkItem;
  tenantId: string;
}

function localDateTime(value: string | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
}

export function TaskSchedulingForm({
  item,
  tenantId,
}: TaskSchedulingFormProps) {
  const { t, language } = useTranslation();
  const { client } = useTeamHubRuntime();
  const queries = useQueryClient();
  const activeOverride =
    item.scheduling?.override_priority !== undefined &&
    (!item.scheduling.override_expires_at ||
      new Date(item.scheduling.override_expires_at).getTime() > Date.now());
  const [score, setScore] = useState(
    activeOverride
      ? item.scheduling!.override_priority!
      : (item.scheduling?.base_priority ??
          { low: 20, medium: 50, high: 75, urgent: 95 }[item.priority]),
  );
  const [deadline, setDeadline] = useState(
    localDateTime(item.scheduling?.deadline),
  );
  const [manual, setManual] = useState(activeOverride);
  const [manualChanged, setManualChanged] = useState(false);
  const effectiveManual = manual && (activeOverride || manualChanged);
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () =>
      teamHubData(
        client.api.PATCH("/v0/work-items/{workItemId}", {
          params: {
            path: { workItemId: item.id },
            header: idempotencyHeader(createTeamHubIdempotencyKey()),
          },
          body: {
            expected_version: item.version,
            scheduling: {
              ...item.scheduling,
              base_priority: manualChanged
                ? score
                : (item.scheduling?.base_priority ?? score),
              override_priority: effectiveManual ? score : undefined,
              override_expires_at:
                effectiveManual &&
                activeOverride &&
                !manualChanged &&
                score === item.scheduling?.override_priority
                  ? item.scheduling?.override_expires_at
                  : undefined,
              deadline: deadline ? new Date(deadline).toISOString() : undefined,
              reason: reason.trim(),
              updated_at: undefined,
            },
          },
        }),
      ),
    onSuccess: () =>
      queries.invalidateQueries({
        queryKey: ["teamhub", tenantId, "work-items"],
      }),
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }
  const fieldClass =
    "w-full rounded border border-app-border bg-app-surface p-2 text-foreground";
  return (
    <section
      aria-label={t(m.title)}
      className="space-y-3 border-t border-app-border pt-4 text-xs"
    >
      <h3 className="font-medium">{t(m.title)}</h3>
      <p className="text-muted-foreground">{t(m.policy)}</p>
      {item.scheduling?.reason ? <p>{item.scheduling.reason}</p> : null}
      {item.scheduling_history?.length ? (
        <ol className="space-y-2" aria-label={t(m.history)}>
          {item.scheduling_history.map((event, index) => (
            <li key={`${event.occurred_at}:${index}`}>
              <span>
                {event.old?.override_priority ??
                  event.old?.base_priority ??
                  "—"}{" "}
                → {event.new.override_priority ?? event.new.base_priority}
              </span>
              <p>{event.new.reason}</p>
              <time dateTime={event.occurred_at}>
                {new Date(event.occurred_at).toLocaleString(
                  formatLocale(language),
                )}
              </time>
            </li>
          ))}
        </ol>
      ) : null}
      <form onSubmit={submit} className="space-y-3">
        <label className="block space-y-1">
          <span>{t(m.score)}</span>
          <input
            className={fieldClass}
            type="number"
            min={0}
            max={100}
            step={1}
            required
            value={score}
            onChange={(event) => {
              setScore(event.currentTarget.valueAsNumber);
              setManualChanged(true);
            }}
          />
        </label>
        <label className="block space-y-1">
          <span>{t(m.deadline)}</span>
          <input
            className={fieldClass}
            type="datetime-local"
            value={deadline}
            onChange={(event) => setDeadline(event.currentTarget.value)}
          />
        </label>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={effectiveManual}
            onChange={(event) => {
              setManual(event.currentTarget.checked);
              setManualChanged(true);
            }}
          />
          <span>{t(m.manual)}</span>
        </label>
        <label className="block space-y-1">
          <span>{t(m.reason)}</span>
          <input
            className={fieldClass}
            required
            maxLength={1000}
            value={reason}
            onChange={(event) => setReason(event.currentTarget.value)}
          />
        </label>
        <Button
          type="submit"
          size="compact"
          tone="secondary"
          disabled={save.isPending || !reason.trim()}
          data-voice-risk="confirm"
        >
          {t(m.save)}
        </Button>
        {save.isError ? (
          <p role="alert" className="text-app-danger">
            {save.error.message}
          </p>
        ) : null}
        {save.isSuccess ? <p role="status">{t(m.saved)}</p> : null}
      </form>
    </section>
  );
}
