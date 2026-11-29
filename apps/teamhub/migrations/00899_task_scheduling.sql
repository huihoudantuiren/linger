-- +goose Up
CREATE TABLE public.task_scheduling (
    work_item_id text PRIMARY KEY REFERENCES public.work_items(id) ON DELETE CASCADE,
    metadata jsonb NOT NULL CHECK (jsonb_typeof(metadata) = 'object'),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE public.task_scheduling_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    work_item_id text NOT NULL REFERENCES public.work_items(id) ON DELETE CASCADE,
    actor_id text NOT NULL REFERENCES public.actors(id),
    old_metadata jsonb,
    new_metadata jsonb NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX task_scheduling_events_item ON public.task_scheduling_events(work_item_id, id DESC);
-- +goose Down
DROP TABLE public.task_scheduling_events;
DROP TABLE public.task_scheduling;
