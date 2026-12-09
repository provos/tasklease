import { describe, expect, it } from "vitest";
import { health, summarize, type Health } from "./health.ts";
import { mockSnapshot } from "./mock/snapshot.ts";

const NOW = 1_762_600_000_000;

function board(scenario: Parameters<typeof mockSnapshot>[0]): Health {
  return health(mockSnapshot(scenario, 24, NOW));
}

describe("operator health", () => {
  it("raises the busy board's incident, most severe first", () => {
    const result = board("busy");
    expect(result.alerts.map((alert) => [alert.level, alert.subject])).toEqual([
      ["critical", "windows-1 down"],
      ["critical", "verify/linux/error"],
      ["critical", "verify/windows"],
      ["critical", "verify/macos"],
    ]);
    const windows = result.alerts.find((a) => a.subject === "verify/windows")!;
    expect(windows.detail).toBe("no live worker · 2 tasks waiting");
    expect(
      result.alerts.find((a) => a.subject === "verify/macos")!.detail,
    ).toBe("no live worker; lease lapsed on 1 task · 1 task waiting");
  });

  it("classifies machines and workers from polls and held leases", () => {
    const machines = Object.fromEntries(
      board("busy").machines.map((m) => [
        m.identity,
        [m.state, m.workers.map((w) => `${w.worker}:${w.state}`)],
      ]),
    );
    expect(machines).toEqual({
      "windows-1": ["down", ["build-a:down", "verify-a:down"]],
      "mac-1": ["live", ["verify-a:lapsed"]],
      adviser: ["busy", ["opus:busy"]],
      "linux-1": ["busy", ["verify-a:busy", "verify-b:busy"]],
    });
  });

  it("does not mistake a long build for a dead machine", () => {
    const result = board("building");
    expect(result.alerts).toEqual([]);
    const windows = result.machines.find((m) => m.identity === "windows-1")!;
    expect(windows.state).toBe("busy");
    expect(
      Object.fromEntries(windows.workers.map((w) => [w.worker, w.state])),
    ).toEqual({ "build-a": "busy", "verify-a": "waiting" });
    expect(
      result.topics.find((t) => t.topic === "verify/windows"),
    ).toMatchObject({ level: "ok", serving: 1, seen: 1 });
  });

  it("sorts topics by severity and keeps replies out of the work totals", () => {
    const result = board("busy");
    expect(result.topics.map((t) => [t.topic, t.level])).toEqual([
      ["verify/linux/error", "critical"],
      ["verify/windows", "critical"],
      ["verify/macos", "critical"],
      ["verify/linux", "ok"],
      ["advise", "ok"],
      ["build/windows", "idle"],
    ]);
    expect(result.otherTopics.map((t) => [t.topic, t.role])).toEqual([
      ["verified/agent-claude-a1", "reply"],
    ]);
    expect(result.waiting).toBe(5);
    expect(result.held).toBe(3);
  });

  it("joins each pending request to its task", () => {
    const requests = board("busy").requests.map((r) => [
      r.request.topic,
      r.level,
      r.status,
      r.summary,
    ]);
    expect(requests).toEqual([
      ["verify/linux", "critical", "Moved to verify/linux/error", "pr 1030"],
      [
        "verify/windows",
        "critical",
        "Queued 1 of 2, no live worker",
        "pr 1031 · sha 3497557d · tier pr",
      ],
      [
        "verify/linux",
        "ok",
        "Running on verify-a on linux-1, lease 4 min left",
        "pr 1031 · sha 3497557d · tier pr",
      ],
    ]);
    expect(board("building").requests.map((r) => r.status)).toEqual([
      "Running on build-a on windows-1, lease 7 min left",
      "Queued 1 of 1",
      "Running on verify-a on linux-1, lease 8 min left",
    ]);
  });

  it("keeps a running request matched after another fencing-ID rotation", () => {
    const value = mockSnapshot("building", 24, NOW);
    const request = value.local.requests.find(
      (r) => r.topic === "build/windows",
    )!;
    const task = value.domains[0].topics.find((t) => t.topic === request.topic)!
      .tasks[0];
    expect(task.origin_id).toBe(request.origin_id);
    expect(task.id).not.toBe(request.origin_id);
    task.id = "t_01ARZ3NDEKTSV4RRFFQ69G5FAV";
    expect(
      health(value).requests.find((r) => r.request === request)!.status,
    ).toBe("Running on build-a on windows-1, lease 7 min left");
  });

  it("finds an error successor even when the original topic is absent", () => {
    const value = mockSnapshot("busy", 24, NOW);
    value.domains[0].topics = value.domains[0].topics.filter(
      (topic) => topic.topic !== "verify/linux",
    );
    expect(
      health(value).requests.find((r) => r.summary === "pr 1030"),
    ).toMatchObject({
      level: "critical",
      status: "Moved to verify/linux/error",
    });
  });

  it("reports a lapsed request when the service makes its task available", () => {
    const value = mockSnapshot("building", 24, NOW);
    const request = value.local.requests.find(
      (r) => r.topic === "build/windows",
    )!;
    const topic = value.domains[0].topics.find(
      (t) => t.topic === request.topic,
    )!;
    topic.tasks[0].lease_until = NOW - 60_000;
    topic.tasks[0].state = "available";
    topic.available = 1;
    topic.held = 0;
    topic.oldest_available_at = topic.tasks[0].created_at;
    const result = health(value);
    expect(result.requests.find((r) => r.request === request)).toMatchObject({
      level: "warning",
      status: "Lease lapsed 1 min ago (build-a on windows-1)",
    });
    expect(
      result.topics.find((t) => t.topic === "build/windows")!.reasons,
    ).toContain("lease lapsed on 1 task");
    expect(
      result.machines
        .flatMap((machine) => machine.workers)
        .find((w) => w.identity === "windows-1" && w.worker === "build-a")!
        .state,
    ).toBe("lapsed");
  });

  it("is quiet on an empty board and flags undeclared domains", () => {
    const empty = board("empty");
    expect(empty.alerts).toEqual([]);
    expect(empty.undeclaredDomains).toEqual([
      "github.com/provos/fluxshoteditor",
    ]);
    expect(board("busy").undeclaredDomains).toEqual([]);
  });

  it("flags an unserved backlog in the large scenario", () => {
    const flood = board("large").topics.find(
      (t) => t.topic === "verify/flood",
    )!;
    expect(flood.level).toBe("critical");
    expect(flood.reasons).toEqual(["no live worker"]);
  });

  it("summarizes request data on one line", () => {
    expect(summarize({ pr: 7, draft: false, nested: { a: 1 } })).toBe(
      "pr 7 · draft false",
    );
    expect(summarize({ nested: { a: 1 } })).toBe("{…}");
    expect(summarize({ note: "x".repeat(70) })).toBe(`note ${"x".repeat(57)}…`);
  });

  it("handles 0.7.x snapshots missing last_renewed_at, active, and active_waiters", () => {
    const value = mockSnapshot("busy", 24, NOW);
    for (const topic of value.domains[0].topics) {
      delete (topic as unknown as Record<string, unknown>).active_waiters;
      for (const poller of topic.pollers) {
        delete (poller as unknown as Record<string, unknown>).last_renewed_at;
        delete (poller as unknown as Record<string, unknown>).active;
      }
    }
    const result = health(value);
    expect(
      result.topics.every(
        (t) => Number.isFinite(t.activeWaiters) && t.activeWaiters === 0,
      ),
    ).toBe(true);
    expect(
      result.machines.every((m) =>
        m.workers.every((w) => w.lastRenewedAt === null && w.active === false),
      ),
    ).toBe(true);
  });

  it("aggregates multi-topic pollers independently and treats active or truncated-renewing workers as healthy", () => {
    const value = mockSnapshot("empty", 24, NOW);
    value.domains[0].topics = [
      {
        topic: "work/a",
        available: 120,
        held: 1,
        oldest_available_at: NOW - 120_000,
        declared: true,
        active_waiters: 0,
        truncated: true,
        pollers: [
          {
            identity: "host-1",
            worker: "worker-1",
            last_polled_at: NOW - 20 * 60_000,
            last_owned_at: NOW - 20 * 60_000,
            last_renewed_at: NOW - 190_000, // within 4m RENEW_LIVE_MS (> 180s renew_every)
            active: false,
          },
        ],
        tasks: [],
      },
      {
        topic: "work/b",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: true,
        active_waiters: 1,
        pollers: [
          {
            identity: "host-1",
            worker: "worker-1",
            // Newer last_polled_at on work/b must NOT clobber work/a's last_renewed_at!
            last_polled_at: NOW - 15 * 60_000,
            last_owned_at: null,
            last_renewed_at: null,
            active: false,
          },
          {
            identity: "host-2",
            worker: "worker-2",
            last_polled_at: NOW - 15 * 60_000,
            last_owned_at: null,
            last_renewed_at: null,
            active: true,
          },
        ],
        tasks: [],
      },
    ];
    const result = health(value);
    const host1 = result.machines.find((m) => m.identity === "host-1")!;
    expect(host1.state).toBe("busy");
    expect(host1.workers[0]).toMatchObject({
      state: "busy",
      lastPolledAt: NOW - 15 * 60_000,
      lastRenewedAt: NOW - 190_000,
      active: false,
    });
    const host2 = result.machines.find((m) => m.identity === "host-2")!;
    expect(host2.state).toBe("live");
    expect(host2.workers[0]).toMatchObject({
      state: "live",
      lastPolledAt: NOW - 15 * 60_000,
      active: true,
    });
    expect(result.topics.find((t) => t.topic === "work/b")!.activeWaiters).toBe(
      1,
    );
    expect(result.alerts).toEqual([]);
  });

  it("does not cross-contaminate truncated queues, expired renewals, or held=0 topics", () => {
    const value = mockSnapshot("empty", 24, NOW);
    value.domains[0].topics = [
      {
        topic: "work/truncated-other",
        available: 120,
        held: 1,
        oldest_available_at: NOW - 60_000,
        declared: true,
        active_waiters: 0,
        truncated: true,
        pollers: [
          {
            identity: "host-cross",
            worker: "worker-1",
            last_polled_at: NOW - 20 * 60_000,
            last_owned_at: null,
            last_renewed_at: null,
            active: false,
          },
          {
            identity: "host-expired",
            worker: "worker-1",
            last_polled_at: NOW - 20 * 60_000,
            last_owned_at: NOW - 20 * 60_000,
            last_renewed_at: NOW - 5 * 60_000,
            active: false,
          },
        ],
        tasks: [],
      },
      {
        topic: "work/untruncated-done",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: true,
        active_waiters: 0,
        pollers: [
          {
            identity: "host-cross",
            worker: "worker-1",
            last_polled_at: NOW - 20 * 60_000,
            last_owned_at: NOW - 20 * 60_000,
            last_renewed_at: NOW - 60_000,
            active: false,
          },
        ],
        tasks: [],
      },
      {
        topic: "work/truncated-no-held",
        available: 120,
        held: 0,
        oldest_available_at: NOW - 60_000,
        declared: true,
        active_waiters: 0,
        truncated: true,
        pollers: [
          {
            identity: "host-noheld",
            worker: "worker-1",
            last_polled_at: NOW - 20 * 60_000,
            last_owned_at: NOW - 20 * 60_000,
            last_renewed_at: NOW - 60_000,
            active: false,
          },
        ],
        tasks: [],
      },
    ];
    const result = health(value);
    const byIdentity = Object.fromEntries(
      result.machines.map((m) => [m.identity, m.state]),
    );
    expect(byIdentity).toEqual({
      "host-cross": "down",
      "host-expired": "down",
      "host-noheld": "down",
    });
  });

  it("keeps a worker busy when renewing a truncated task despite a visible lapsed task, and alerts >24h renewed workers as down", () => {
    const value = mockSnapshot("empty", 24, NOW);
    const dayMs = 24 * 60 * 60_000;
    value.domains[0].topics = [
      {
        topic: "work/truncated",
        available: 100,
        held: 1,
        oldest_available_at: NOW - 60_000,
        declared: true,
        active_waiters: 0,
        truncated: true,
        pollers: [
          {
            identity: "host-busy",
            worker: "worker-1",
            last_polled_at: NOW - 20 * 60_000,
            last_owned_at: NOW - 20 * 60_000,
            last_renewed_at: NOW - 60_000,
            active: false,
          },
          {
            identity: "host-longjob",
            worker: "worker-1",
            last_polled_at: NOW - dayMs - 60_000,
            last_owned_at: NOW - dayMs - 60_000,
            last_renewed_at: NOW - 15 * 60_000,
            active: false,
          },
        ],
        tasks: [
          {
            id: "t_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            origin_id: "t_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            created_at: NOW - 30 * 60_000,
            lease_until: NOW - 5 * 60_000,
            owned_count: 1,
            creator: "agent-1",
            owner: { identity: "host-busy", worker: "worker-1" },
            owned_at: NOW - 25 * 60_000,
            state: "available",
          },
        ],
      },
    ];
    const result = health(value);
    const busy = result.machines.find((m) => m.identity === "host-busy")!;
    expect(busy.state).toBe("busy");
    expect(busy.workers[0]!.state).toBe("busy");
    const longJob = result.machines.find((m) => m.identity === "host-longjob")!;
    expect(longJob.state).toBe("down");
    expect(longJob.workers[0]!.state).toBe("down");
    expect(result.alerts.some((a) => a.subject === "host-longjob down")).toBe(
      true,
    );
  });

  it("marks only empty secondary topics without live pollers or waiters as quiet", () => {
    const value = mockSnapshot("empty", 24, NOW);
    value.domains[0].topics = [
      {
        topic: "work/declared-empty",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: true,
        active_waiters: 0,
        pollers: [],
        tasks: [],
      },
      {
        topic: "inbox/ghost",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: false,
        active_waiters: 0,
        pollers: [
          {
            identity: "host-1",
            worker: "cli",
            last_polled_at: NOW - 10 * 60_000,
            last_owned_at: null,
            last_renewed_at: null,
            active: false,
          },
        ],
        tasks: [],
      },
      {
        topic: "inbox/live-poll",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: false,
        active_waiters: 0,
        pollers: [
          {
            identity: "host-1",
            worker: "cli",
            last_polled_at: NOW - 60_000,
            last_owned_at: null,
            last_renewed_at: null,
            active: false,
          },
        ],
        tasks: [],
      },
      {
        topic: "inbox/parked-waiter",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: false,
        active_waiters: 1,
        pollers: [],
        tasks: [],
      },
      {
        topic: "inbox/has-task",
        available: 1,
        held: 0,
        oldest_available_at: NOW - 60_000,
        declared: false,
        active_waiters: 0,
        pollers: [],
        tasks: [],
      },
    ];
    const result = health(value);
    expect(result.topics[0]).toMatchObject({
      topic: "work/declared-empty",
      quiet: false,
    });
    const byTopic = Object.fromEntries(
      result.otherTopics.map((topic) => [topic.topic, topic.quiet]),
    );
    expect(byTopic).toEqual({
      "inbox/ghost": true,
      "inbox/live-poll": false,
      "inbox/parked-waiter": false,
      "inbox/has-task": false,
    });
  });

  it("uses neutral status text when a pending request is no longer on the board", () => {
    const value = mockSnapshot("building", 24, NOW);
    const request = value.local.requests[0]!;
    value.domains[0].topics = [];
    const result = health(value);
    expect(result.requests.find((r) => r.request === request)?.status).toBe(
      "No longer on the board; no local reply received",
    );
  });

  it("keeps declared work queues visible when another domain or domain-less reply shares the topic name", () => {
    const value = mockSnapshot("empty", 24, NOW);
    const domainA = structuredClone(value.domains[0]);
    const domainB = structuredClone(value.domains[0]);
    domainA.domain = "alpha";
    domainB.domain = "beta";
    domainA.topics = [
      {
        topic: "jobs",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: false,
        active_waiters: 0,
        pollers: [],
        tasks: [],
      },
      {
        topic: "reports",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: false,
        active_waiters: 0,
        pollers: [],
        tasks: [],
      },
    ];
    domainB.topics = [
      {
        topic: "jobs",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: true,
        active_waiters: 0,
        pollers: [],
        tasks: [],
      },
      {
        topic: "reports",
        available: 0,
        held: 0,
        oldest_available_at: null,
        declared: true,
        active_waiters: 0,
        pollers: [],
        tasks: [],
      },
    ];
    value.domains = [domainA, domainB];
    value.local.requests = [
      {
        agent_id: "agent-a",
        origin_id: "t_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        domain: "alpha",
        topic: "work/run",
        reply_topic: "jobs",
        created_at: NOW - 60_000,
        state: "pending",
        data: {},
      },
    ];
    value.local.replies = [
      {
        agent_id: "agent-a",
        task_id: "t_01ARZ3NDEKTSV4RRFFQ69G5FAW",
        origin_id: "t_01ARZ3NDEKTSV4RRFFQ69G5FAW",
        topic: "reports",
        creator: "worker-a",
        created_at: NOW - 60_000,
        received_at: NOW - 30_000,
        matched: false,
        duplicate: false,
        data: {},
      },
    ];

    const result = health(value);
    expect(
      result.topics.map((t) => [t.domain, t.topic, t.role, t.quiet]),
    ).toEqual([
      ["beta", "jobs", "work", false],
      ["beta", "reports", "work", false],
    ]);
    expect(
      result.otherTopics.map((t) => [t.domain, t.topic, t.role, t.quiet]),
    ).toEqual([
      ["alpha", "jobs", "reply", true],
      ["alpha", "reports", "reply", true],
    ]);
  });
});
