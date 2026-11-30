//go:build pi_integration && !windows

package native

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
)

func piAdmissionRelease(t *testing.T) (chan struct{}, func()) {
	t.Helper()
	channel := make(chan struct{})
	var once sync.Once
	release := func() { once.Do(func() { close(channel) }) }
	t.Cleanup(release)
	return channel, release
}

func piAdmissionHas(trace *piAdmissionTrace, kind, id string) bool {
	return slices.Contains(trace.snapshot(), piAdmissionRecord{kind, id})
}

func piAdmissionReport(t *testing.T, trace *piAdmissionTrace) {
	t.Helper()
	encoded, err := json.Marshal(trace.snapshot())
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("admission_trace=%s", encoded)
}

func TestPiRequestAdmissionHooksFailOpen(t *testing.T) {
	for _, hook := range []string{"before_provider_headers", "before_provider_request"} {
		t.Run(hook, func(t *testing.T) {
			trace := &piAdmissionTrace{changed: make(chan struct{})}
			backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				trace.add("backend", "hooks")
				piAdmissionSSE(w, "hooks", "")
			}))
			t.Cleanup(backend.Close)
			gate := piNewAdmissionGate(t, backend, trace)
			blocked, release := piAdmissionRelease(t)
			hookServer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				trace.add("hook", "hooks")
				select {
				case <-blocked:
				case <-r.Context().Done():
				}
			}))
			t.Cleanup(hookServer.Close)
			t.Cleanup(release)
			computer, err := filepath.Abs("../../../..")
			if err != nil {
				t.Fatal(err)
			}
			extension := filepath.Join(t.TempDir(), "extension.mjs")
			managed := (&url.URL{Scheme: "file", Path: filepath.Join(computer, "tools", "pi-mcp.mjs")}).String()
			source := fmt.Sprintf(`import managed from %q;
export default async function(pi) {
  await managed(pi);
  pi.on(%q, async () => {
    await fetch(%q);
    throw new Error("fixture admission denied");
  });
}
`, managed, hook, hookServer.URL)
			if err := os.WriteFile(extension, []byte(source), 0o600); err != nil {
				t.Fatal(err)
			}
			home := piNewAdmissionHome(t, gate, extension)
			ctx, cancel := context.WithCancel(t.Context())
			t.Cleanup(cancel)
			run := home.start(t, ctx, piAdmissionPrompt{Workflow: "hooks"})
			trace.wait(t, "hook", "hooks")
			if piAdmissionHas(trace, "queued", "hooks") {
				t.Fatal("request bypassed a pending hook")
			}
			release()
			piAdmissionCompleted(t, run, "hooks")
			if !piAdmissionHas(trace, "backend", "hooks") {
				t.Fatal("expected the pinned Pi to swallow the hook exception")
			}
			piAdmissionReport(t, trace)
		})
	}
}

func TestPiRequestAdmissionOverlapsNativeToolWait(t *testing.T) {
	trace := &piAdmissionTrace{changed: make(chan struct{})}
	var calls, active, peak atomic.Int32
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		data, _ := io.ReadAll(r.Body)
		prompt, hasTool, err := piAdmissionInput(data)
		if err != nil {
			t.Error(err)
			http.Error(w, "invalid fixture input", http.StatusBadRequest)
			return
		}
		calls.Add(1)
		n := active.Add(1)
		if n != 1 {
			t.Errorf("physical request limit exceeded: %d", n)
		}
		if n > peak.Load() {
			peak.Store(n)
		}
		defer active.Add(-1)
		trace.add("backend", prompt.Workflow)
		tool := prompt.Tool
		if hasTool {
			tool = ""
		}
		piAdmissionSSE(w, prompt.Workflow, tool)
	}))
	t.Cleanup(backend.Close)
	gate := piNewAdmissionGate(t, backend, trace)
	toolBlocked, releaseTool := piAdmissionRelease(t)
	toolServer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		trace.add("tool_wait", "A")
		select {
		case <-toolBlocked:
			_, _ = io.WriteString(w, "owned tool input\n")
		case <-r.Context().Done():
		}
	}))
	t.Cleanup(toolServer.Close)
	t.Cleanup(releaseTool)
	a := piNewAdmissionHome(t, gate, "")
	b := piNewAdmissionHome(t, gate, "")
	node, err := exec.LookPath("node")
	if err != nil {
		t.Fatal(err)
	}
	script := filepath.Join(a.dir, "tool.mjs")
	source := fmt.Sprintf(`import {writeFile} from "node:fs/promises";
const response = await fetch(%q);
if (!response.ok) throw new Error("fixture input unavailable");
const input = await response.text();
await writeFile("effect.txt", input, {flag:"wx"});
console.log(JSON.stringify({committed:true}));
`, toolServer.URL)
	if err := os.WriteFile(script, []byte(source), 0o600); err != nil {
		t.Fatal(err)
	}
	quote := func(s string) string { return "'" + strings.ReplaceAll(s, "'", "'\"'\"'") + "'" }
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	runA := a.start(t, ctx, piAdmissionPrompt{Workflow: "A", Tool: quote(node) + " " + quote(script)})
	trace.wait(t, "tool_wait", "A")
	piAdmissionCompleted(t, b.start(t, ctx, piAdmissionPrompt{Workflow: "B"}), "B")
	trace.add("completed", "B")
	if _, err := os.Stat(filepath.Join(a.dir, "effect.txt")); !os.IsNotExist(err) {
		t.Fatalf("A's tool completed before release: %v", err)
	}
	releaseTool()
	piAdmissionCompleted(t, runA, "A")
	trace.add("completed", "A")
	data, err := os.ReadFile(filepath.Join(a.dir, "effect.txt"))
	if err != nil || string(data) != "owned tool input\n" {
		t.Fatalf("committed tool output = %q, %v", data, err)
	}
	if calls.Load() != 3 || peak.Load() != 1 || active.Load() != 0 {
		t.Fatalf("calls=%d peak=%d active=%d", calls.Load(), peak.Load(), active.Load())
	}
	t.Logf("requests=3 peak_backend=1 effect_sha256=%x", sha256.Sum256(data))
	piAdmissionReport(t, trace)
}

func TestPiRequestAdmissionCancellationDrainsUpstream(t *testing.T) {
	trace := &piAdmissionTrace{changed: make(chan struct{})}
	blocked, release := piAdmissionRelease(t)
	var calls, active, peak atomic.Int32
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		data, _ := io.ReadAll(r.Body)
		prompt, _, err := piAdmissionInput(data)
		if err != nil {
			t.Error(err)
			return
		}
		calls.Add(1)
		n := active.Add(1)
		if n != 1 {
			t.Errorf("physical request limit exceeded: %d", n)
		}
		if n > peak.Load() {
			peak.Store(n)
		}
		defer active.Add(-1)
		trace.add("backend", prompt.Workflow)
		if prompt.Workflow == "A" {
			w.Header().Set("Content-Type", "text/event-stream")
			w.Header().Set("Trailer", piAdmissionStopTrailer)
			w.WriteHeader(http.StatusOK)
			w.(http.Flusher).Flush()
			<-blocked
		}
		piAdmissionSSE(w, prompt.Workflow, "")
		trace.add("backend_stopped", prompt.Workflow)
	}))
	t.Cleanup(backend.Close)
	t.Cleanup(release)
	gate := piNewAdmissionGate(t, backend, trace)
	a := piNewAdmissionHome(t, gate, "")
	b := piNewAdmissionHome(t, gate, "")
	c := piNewAdmissionHome(t, gate, "")
	ctxA, cancelA := context.WithCancel(t.Context())
	ctxB, cancelB := context.WithCancel(t.Context())
	ctxC, cancelC := context.WithCancel(t.Context())
	t.Cleanup(cancelA)
	t.Cleanup(cancelB)
	t.Cleanup(cancelC)
	runA := a.start(t, ctxA, piAdmissionPrompt{Workflow: "A"})
	trace.wait(t, "backend", "A")
	runB := b.start(t, ctxB, piAdmissionPrompt{Workflow: "B"})
	trace.wait(t, "queued", "B")
	cancelB()
	_, outB := piCollect(t, runB)
	trace.wait(t, "queued_cancelled", "B")
	if outB.Status != piStatusCancelled || !outB.ExitConfirmed || outB.ExitUnconfirmed {
		t.Fatalf("queued cancellation = %+v", outB)
	}
	runC := c.start(t, ctxC, piAdmissionPrompt{Workflow: "C"})
	trace.wait(t, "queued", "C")
	cancelA()
	_, outA := piCollect(t, runA)
	if outA.Status != piStatusCancelled || !outA.ExitConfirmed || outA.ExitUnconfirmed {
		t.Fatalf("active cancellation = %+v", outA)
	}
	trace.add("native_exit_confirmed", "A")
	if active.Load() != 1 || calls.Load() != 1 || piAdmissionHas(trace, "dispatched", "C") {
		t.Fatalf("cancellation released capacity while upstream was active: %+v", trace.snapshot())
	}
	release()
	piAdmissionCompleted(t, runC, "C")
	if calls.Load() != 2 || peak.Load() != 1 || active.Load() != 0 {
		t.Fatalf("calls=%d peak=%d active=%d", calls.Load(), peak.Load(), active.Load())
	}
	t.Log("requests=2 peak_backend=1 queued_cancelled_without_dispatch=1")
	piAdmissionReport(t, trace)
}

func TestPiRequestAdmissionTransportFailureRetainsPermit(t *testing.T) {
	trace := &piAdmissionTrace{changed: make(chan struct{})}
	blocked, release := piAdmissionRelease(t)
	var calls, active atomic.Int32
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		active.Add(1)
		defer active.Add(-1)
		w.Header().Set("Content-Type", "text/event-stream")
		w.WriteHeader(http.StatusOK)
		w.(http.Flusher).Flush()
		connection, _, err := w.(http.Hijacker).Hijack()
		if err != nil {
			t.Error(err)
			return
		}
		_ = connection.Close()
		// Loss of the HTTP connection does not stop this owned backend work.
		<-blocked
	}))
	t.Cleanup(backend.Close)
	t.Cleanup(release)
	gate := piNewAdmissionGate(t, backend, trace)
	a := piNewAdmissionHome(t, gate, "")
	b := piNewAdmissionHome(t, gate, "")
	ctxA, cancelA := context.WithCancel(t.Context())
	ctxB, cancelB := context.WithCancel(t.Context())
	t.Cleanup(cancelA)
	t.Cleanup(cancelB)
	runA := a.start(t, ctxA, piAdmissionPrompt{Workflow: "A"})
	trace.wait(t, "unconfirmed", "A")
	runB := b.start(t, ctxB, piAdmissionPrompt{Workflow: "B"})
	trace.wait(t, "queued", "B")
	if calls.Load() != 1 || active.Load() != 1 || len(gate.permit) != 0 || piAdmissionHas(trace, "dispatched", "B") {
		t.Fatalf("unconfirmed work released capacity: %+v", trace.snapshot())
	}
	cancelA()
	cancelB()
	_, outA := piCollect(t, runA)
	_, outB := piCollect(t, runB)
	trace.wait(t, "queued_cancelled", "B")
	if !outA.ExitConfirmed || !outB.ExitConfirmed || outB.Status != piStatusCancelled {
		t.Fatalf("transport failure cleanup A=%+v B=%+v", outA, outB)
	}
	if calls.Load() != 1 || piAdmissionHas(trace, "released", "A") {
		t.Fatalf("uncertain request retried or released: %+v", trace.snapshot())
	}
	release()
	t.Log("requests=1 unconfirmed_permits_retained=1")
	t.Logf("native_status_after_transport_failure=%s", outA.Status)
	piAdmissionReport(t, trace)
}

func TestPiRequestAdmissionCleanEOFWithoutStopAck(t *testing.T) {
	trace := &piAdmissionTrace{changed: make(chan struct{})}
	var calls atomic.Int32
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		piAdmissionSSE(w, "A", "")
		w.Header().Del(piAdmissionStopTrailer)
	}))
	t.Cleanup(backend.Close)
	gate := piNewAdmissionGate(t, backend, trace)
	a := piNewAdmissionHome(t, gate, "")
	b := piNewAdmissionHome(t, gate, "")
	ctxA, cancelA := context.WithCancel(t.Context())
	ctxB, cancelB := context.WithCancel(t.Context())
	t.Cleanup(cancelA)
	t.Cleanup(cancelB)
	runA := a.start(t, ctxA, piAdmissionPrompt{Workflow: "A"})
	trace.wait(t, "unconfirmed", "A")
	piAdmissionCompleted(t, runA, "A")
	runB := b.start(t, ctxB, piAdmissionPrompt{Workflow: "B"})
	trace.wait(t, "queued", "B")
	if calls.Load() != 1 || len(gate.permit) != 0 || piAdmissionHas(trace, "dispatched", "B") {
		t.Fatalf("ordinary EOF released an unconfirmed permit: %+v", trace.snapshot())
	}
	cancelB()
	_, outcome := piCollect(t, runB)
	trace.wait(t, "queued_cancelled", "B")
	if outcome.Status != piStatusCancelled || !outcome.ExitConfirmed || outcome.ExitUnconfirmed {
		t.Fatalf("queued cancellation = %+v", outcome)
	}
	t.Log("requests=1 successful_native_outcome_without_stop_ack=1 unconfirmed_permits_retained=1")
	piAdmissionReport(t, trace)
}
