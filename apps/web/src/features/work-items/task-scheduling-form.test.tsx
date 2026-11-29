import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TeamHubRuntimeProvider } from "@/features/teamhub/teamhub-runtime";
import type { TeamHubWorkItem } from "@/features/teamhub/teamhub-types";
import { createTestTeamHubRuntime } from "@/test/teamhub-test-runtime";
import { teamHubErrorResponse } from "@/test/teamhub-test-server";
import { TaskSchedulingForm } from "./task-scheduling-form";

afterEach(() => vi.useRealTimers());

function setup(
  fail = false,
  scheduling: TeamHubWorkItem["scheduling"] = {
    base_priority: 20,
    reason: "Original plan",
  },
) {
  const runtime = createTestTeamHubRuntime();
  const actor = runtime.seed.identity.actors[0]!;
  const item: TeamHubWorkItem = {
    id: "task-existing",
    tenant_id: actor.tenant_id,
    number: 1,
    kind: "task",
    title: "Coursework",
    description: "",
    priority: "low",
    state: "in_progress",
    version: 4,
    created_by: actor,
    updated_by: actor,
    referenced_actors: [],
    assignees: [],
    explicit_access_grants: [],
    created_at: "2026-11-28T01:00:00Z",
    updated_at: "2026-11-28T01:00:00Z",
    scheduling,
  };
  const patch = vi.fn(({ body }: { body: unknown }) =>
    fail
      ? teamHubErrorResponse(
          409,
          "WORK_ITEM_CONFLICT",
          "Task changed; refresh before retrying",
        )
      : { ...item, ...(body as object), version: 5 },
  );
  runtime.server.on("PATCH", "/v0/work-items/{workItemId}", patch);
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { mutations: { retry: false } } })
      }
    >
      <TeamHubRuntimeProvider runtime={runtime}>
        <TaskSchedulingForm item={item} tenantId={item.tenant_id} />
      </TeamHubRuntimeProvider>
    </QueryClientProvider>,
  );
  return { runtime, patch };
}

describe("Task scheduling form", () => {
  it("updates the existing Task with CAS and a manual priority", async () => {
    const { runtime, patch } = setup();
    fireEvent.change(screen.getByLabelText("Priority (0–100)"), {
      target: { value: "95" },
    });
    fireEvent.click(
      screen.getByLabelText("Keep this priority until I change it"),
    );
    fireEvent.change(screen.getByLabelText("Reason for this change"), {
      target: { value: "Submission moved earlier" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save scheduling" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Scheduling saved",
    );
    expect(patch).toHaveBeenCalledWith(
      expect.objectContaining({
        params: { workItemId: "task-existing" },
        body: {
          expected_version: 4,
          scheduling: {
            base_priority: 95,
            override_priority: 95,
            reason: "Submission moved earlier",
          },
        },
      }),
    );
    expect(
      runtime.server
        .requestsTo("PATCH", "/v0/work-items/{workItemId}")[0]!
        .headers.get("Idempotency-Key"),
    ).toBeTruthy();
  });

  it.each([true, false])(
    "preserves override expiry on a deadline edit only while manual remains %s",
    async (manual) => {
      const expiry = "2026-11-29T20:00:00Z";
      const { runtime } = setup(false, {
        base_priority: 80,
        override_priority: 80,
        override_expires_at: expiry,
        deadline: "2026-11-30T18:00:00Z",
        reason: "Temporary urgency",
      });
      if (!manual) {
        fireEvent.click(
          screen.getByLabelText("Keep this priority until I change it"),
        );
      }
      fireEvent.change(screen.getByLabelText("Deadline (local time)"), {
        target: { value: "2026-11-29T12:00" },
      });
      fireEvent.change(screen.getByLabelText("Reason for this change"), {
        target: { value: "Deadline moved earlier" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Save scheduling" }));
      expect(await screen.findByRole("status")).toHaveTextContent(
        "Scheduling saved",
      );
      const request = runtime.server.requestsTo(
        "PATCH",
        "/v0/work-items/{workItemId}",
      )[0]!;
      const payload = await request.json();
      expect(payload.scheduling.deadline).toBe(
        new Date("2026-11-29T12:00").toISOString(),
      );
      if (manual) {
        expect(payload.scheduling.override_priority).toBe(80);
        expect(payload.scheduling.override_expires_at).toBe(expiry);
      } else {
        expect(payload.scheduling).not.toHaveProperty("override_priority");
        expect(payload.scheduling).not.toHaveProperty("override_expires_at");
      }
    },
  );

  it("shows conflicts without pretending the Task was updated", async () => {
    setup(true);
    fireEvent.change(screen.getByLabelText("Reason for this change"), {
      target: { value: "Can wait" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save scheduling" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Task changed");
    expect(screen.queryByText("Scheduling saved")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Reason for this change")).toHaveValue(
      "Can wait",
    );
  });

  it.each(["2020-01-01T00:00:00Z", "2099-01-01T00:00:00Z"])(
    "a new manual score clears the previous override expiry (%s)",
    async (expiry) => {
      const { runtime } = setup(false, {
        base_priority: 20,
        override_priority: 80,
        override_expires_at: expiry,
        reason: "Temporary urgency",
      });
      const manual = screen.getByLabelText(
        "Keep this priority until I change it",
      );
      if (expiry.startsWith("2020")) {
        expect(manual).not.toBeChecked();
        expect(screen.getByLabelText("Priority (0–100)")).toHaveValue(20);
        fireEvent.click(manual);
      }
      fireEvent.change(screen.getByLabelText("Priority (0–100)"), {
        target: { value: "95" },
      });
      fireEvent.change(screen.getByLabelText("Reason for this change"), {
        target: { value: "Keep this priority until I change it" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Save scheduling" }));
      await screen.findByRole("status");
      const payload = await runtime.server
        .requestsTo("PATCH", "/v0/work-items/{workItemId}")[0]!
        .json();
      expect(payload.scheduling.override_priority).toBe(95);
      expect(payload.scheduling).not.toHaveProperty("override_expires_at");
    },
  );

  it("does not revive a timed override that expires while a deadline is being edited", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-28T00:00:00Z"));
    const { runtime } = setup(false, {
      base_priority: 20,
      override_priority: 80,
      override_expires_at: "2026-11-28T00:01:00Z",
      reason: "Temporary urgency",
    });
    vi.setSystemTime(new Date("2026-11-28T00:02:00Z"));
    fireEvent.change(screen.getByLabelText("Deadline (local time)"), {
      target: { value: "2026-11-29T12:00" },
    });
    expect(
      screen.getByLabelText("Keep this priority until I change it"),
    ).not.toBeChecked();
    fireEvent.change(screen.getByLabelText("Reason for this change"), {
      target: { value: "Deadline only" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save scheduling" }));
    await screen.findByRole("status");
    const payload = await runtime.server
      .requestsTo("PATCH", "/v0/work-items/{workItemId}")[0]!
      .json();
    expect(payload.scheduling.base_priority).toBe(20);
    expect(payload.scheduling).not.toHaveProperty("override_priority");
    expect(payload.scheduling).not.toHaveProperty("override_expires_at");
  });
});
