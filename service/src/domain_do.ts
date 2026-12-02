import { DurableObject } from "cloudflare:workers";
import { failure } from "./errors";
import type {
  CancelRequest,
  CancelResponse,
  ConsumeRequest,
  ConsumeResponse,
  CreateRequest,
  CreateResponse,
  DeleteRequest,
  DeleteResponse,
  HourlyStats,
  MonitorSnapshotRequest,
  OwnRequest,
  OwnResponse,
  Poller,
  ReadRequest,
  ReadResponse,
  RenewRequest,
  RenewResponse,
  Task,
  TaskSummary,
  TasksListRequest,
  TasksListResponse,
  TopicDeclareRequest,
  TopicDeclareResponse,
  TopicPollersRequest,
  TopicPollersResponse,
  TopicsListRequest,
  TopicsListResponse,
} from "./generated/protocol";
import { decodeCursor, encodeCursor, newTaskId } from "./ids";
import { allows, matches } from "./scopes";
import type { Caller, Result } from "./types";

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const KEY_RETENTION_MS = 7 * DAY;
const POLLER_RETENTION_MS = 7 * DAY;
const PAGE_SIZE = 500;
const SNAPSHOT_CHUNK_BYTES = 64 * 1024;
const SNAPSHOT_TTL = 5 * 60 * 1000;
const SNAPSHOT_LIMIT = 2;
const encoder = new TextEncoder();

// Workers' RPC type mapping recursively rewrites JSON unions. Keep the transport
// boundary finite; the Worker validates and types the JSON payload as Data.
export type RpcTask = Omit<Task, "data"> & { data: object };
type RpcTaskResponse<T extends { ok: true; task: Task }> = Omit<T, "task"> & {
  task: RpcTask;
};

type TaskRow = {
  id: string;
  origin_id: string;
  root: number;
  topic: string;
  created_at: number;
  lease_until: number;
  owned_count: number;
  creator: string;
  owner_identity: string | null;
  owner_worker: string | null;
  owned_at: number | null;
  first_owned_at: number | null;
  data: string;
};

type TaskMetadataRow = Omit<TaskRow, "data" | "root" | "first_owned_at">;
type CreateKeyRow = {
  origin_id: string;
  created_at: number;
};
const metadataColumns = `id, origin_id, topic, created_at, lease_until, owned_count, creator,
  owner_identity, owner_worker, owned_at`;

type PollerRow = {
  identity: string;
  worker: string;
  last_polled_at: number;
  last_owned_at: number | null;
  last_renewed_at: number | null;
};

type TopicRow = {
  topic: string;
  available: number;
  held: number;
  oldest_available_at: number | null;
  declared: number;
};

type Snapshot = { id: string; expiresAt: number; chunks: number };

/** How stale a poller row's last_polled_at may get before an empty poll writes it. */
const POLLER_REFRESH_MS = 60_000;

/**
 * Parked waiters per topic. Beyond this, a long poll still attempts its claim
 * but answers at once, so clients fall back to their own poll sleep instead
 * of growing the object.
 */
const MAX_WAITERS_PER_TOPIC = 10_000;
/** Parked waiters per identity and topic, so one identity cannot fill a topic. */
const MAX_WAITERS_PER_IDENTITY = 1_000;
/** The protocol's largest Own wait. */
const MAX_WAIT_MS = 30_000;
/**
 * After a hint, recheck the topic this long later. A hinted waiter whose
 * Worker has gone (its client disconnected) answers `retry` to nobody, so a
 * task still available a whole window after it became available goes to the
 * remaining waiters. A live Worker claims within a few hundred milliseconds;
 * the window leaves room for a slow claim on a busy object.
 */
const HINT_RECHECK_MS = 2_000;
/**
 * Park and claim rounds per long poll. Each round is two Worker-to-object
 * subrequests; a waiter that keeps losing races answers `empty` instead.
 */
const MAX_WAIT_ROUNDS = 20;

/**
 * A parked long poll. It never claims: a hint ends the park call with
 * `retry`, and the Worker makes a separate claim call.
 */
type Waiter = {
  identity: string;
  worker: string;
  /** Topic that delivered the wake hint, or null while waiting. */
  hintedBy: string | null;
  /** Settles a parked waiter early; null while it is not parked. */
  wake: (() => void) | null;
};

/** A topic's waiters and its single wake timer. */
type TopicWaiters = {
  /** Insertion-ordered, so hints go to the longest-waiting caller first. */
  waiters: Set<Waiter>;
  /** Parked waiters per identity, for the per-identity limit. */
  identities: Map<string, number>;
  /** Parked waiters per `${identity}/${worker}`, for O(1) Poller.active checks. */
  workers: Map<string, number>;
  // setTimeout returns a number in Workers; null means no timer is armed.
  timer: ReturnType<typeof setTimeout> | null;
  /** When the armed timer fires. */
  at: number;
  /** When the timer last fired; leases ending later have not been hinted. */
  checked: number;
};

function workerKey(identity: string, worker: string): string {
  // `/` cannot appear in IdentityName, so this key is unambiguous.
  return `${identity}/${worker}`;
}

/**
 * How a park call ended: `retry` (a task may be available; attempt the
 * claim), `timeout` (the wait ended) or `refused` (the wait was not held).
 */
export type ParkResult = "retry" | "timeout" | "refused";

/** Park until a hint (true) or until `delay` elapses (false). */
function park(waiter: Waiter, delay: number): Promise<boolean> {
  if (waiter.hintedBy) return Promise.resolve(true);
  return new Promise<boolean>((resolve) => {
    const timer = setTimeout(() => {
      waiter.wake = null;
      resolve(false);
    }, delay);
    waiter.wake = () => {
      clearTimeout(timer);
      waiter.wake = null;
      resolve(true);
    };
  });
}

export function ownTopics(request: OwnRequest): string[] {
  // The validated wire request contains exactly one selector.
  return request.topics ?? [request.topic!];
}

type OwnStub = Pick<DomainObject, "own" | "park">;

/** An `empty` answered without holding the wait, so the client backs off. */
function waitRefused(): Result<never> {
  const result = failure("empty");
  return { ...result, error: { ...result.error, wait_refused: true } };
}

/** Durable Object errors flag transient failures, including code updates. */
function resetOrRetryable(error: unknown): boolean {
  if (typeof error !== "object" || error === null) return false;
  const flags = error as {
    retryable?: unknown;
    overloaded?: unknown;
    durableObjectReset?: unknown;
  };
  return (
    flags.retryable === true ||
    flags.overloaded === true ||
    flags.durableObjectReset === true
  );
}

/**
 * Worker side of a long poll. Parking and claiming are separate Domain
 * Object calls: a park call never claims, so a park that fails transiently
 * (a deployment or reset object) leased nothing and answers an unheld
 * `empty`, while a failed claim stays an ambiguous 500. A woken waiter always makes one claim
 * attempt, even when its wait has just ended, unless `signal` reports that
 * its client has gone. A wait that ends early after `MAX_WAIT_ROUNDS` lost
 * races says it was not held.
 */
export async function ownWithWait(
  stub: OwnStub,
  request: OwnRequest,
  caller: Caller,
  signal?: AbortSignal,
): Promise<Result<RpcTaskResponse<OwnResponse>>> {
  const wait = request.wait_seconds ?? 0;
  if (wait <= 0) return stub.own(request, caller);
  const deadline = Date.now() + wait * 1000;
  for (let round = 1; ; round++) {
    let parked: ParkResult;
    try {
      parked = await stub.park(
        request,
        caller,
        Math.max(0, deadline - Date.now()),
      );
    } catch (error) {
      // A park claims nothing, so an object reset (a deployment) or an
      // overloaded object safely ends the wait unheld. Anything else is a
      // fault that should surface as a 500.
      console.error({ event: "park_failed", error: String(error) });
      if (resetOrRetryable(error)) return waitRefused();
      throw error;
    }
    if (parked === "timeout") return failure("empty");
    // Nobody would read the answer; leave the task to the next waiter.
    if (signal?.aborted) return failure("empty");
    const result = await stub.own(request, caller);
    // A full topic still makes the claim attempt (and records the poll), but
    // an empty answer says the wait was not held.
    if (parked === "refused") {
      return !result.ok && result.error.code === "empty"
        ? waitRefused()
        : result;
    }
    if (result.ok || result.error.code !== "empty" || Date.now() >= deadline) {
      return result;
    }
    if (round >= MAX_WAIT_ROUNDS) return waitRefused();
  }
}

const pollerQuery = `SELECT identity, worker, last_polled_at, last_owned_at, last_renewed_at FROM pollers
  WHERE topic = ? AND (last_polled_at >= ? OR last_renewed_at >= ?) ORDER BY identity, worker`;

// Reuse the task aggregate for live topic names instead of scanning tasks twice.
const topicQuery = `WITH topics AS (
  SELECT topic FROM counts
  UNION SELECT topic FROM pollers WHERE last_polled_at >= ?
  UNION SELECT topic FROM pollers WHERE last_renewed_at >= ?
  UNION SELECT topic FROM declared_topics
), counts AS (
  SELECT topic, SUM(lease_until <= ?) AS available, SUM(lease_until > ?) AS held,
    MIN(CASE WHEN lease_until <= ? THEN created_at END) AS oldest_available_at
  FROM tasks GROUP BY topic
)
SELECT topics.topic, COALESCE(available, 0) AS available, COALESCE(held, 0) AS held,
  oldest_available_at, declared_topics.topic IS NOT NULL AS declared
FROM topics LEFT JOIN counts ON counts.topic = topics.topic
LEFT JOIN declared_topics ON declared_topics.topic = topics.topic ORDER BY topics.topic`;

/** Persist a projection without retaining its aggregate bytes in the isolate. */
class SnapshotWriter {
  private readonly buffer = new Uint8Array(SNAPSHOT_CHUNK_BYTES);
  private used = 0;
  private chunks = 0;

  constructor(
    private readonly sql: SqlStorage,
    private readonly id: string,
  ) {}

  write(value: string): void {
    const bytes = encoder.encode(value);
    for (let offset = 0; offset < bytes.length;) {
      const count = Math.min(
        bytes.length - offset,
        this.buffer.length - this.used,
      );
      this.buffer.set(bytes.subarray(offset, offset + count), this.used);
      this.used += count;
      offset += count;
      if (this.used === this.buffer.length) this.flush();
    }
  }

  finish(): number {
    this.flush();
    return this.chunks;
  }

  private flush(): void {
    if (this.used === 0) return;
    this.sql.exec(
      "INSERT INTO monitor_snapshot_chunks (snapshot_id, seq, data) VALUES (?, ?, ?)",
      this.id,
      this.chunks++,
      this.buffer.slice(0, this.used).buffer,
    );
    this.used = 0;
  }
}

type StatsRow = Omit<HourlyStats, "completion_latency"> & {
  completion_wait_ms_sum: number;
  completion_after_claim_ms_sum: number;
  completion_count: number;
};
type StatsIncrement = Partial<Omit<StatsRow, "topic" | "hour">>;

// Each entry upgrades the previous version. Version 1 is the foundation's
// schema_version table, and intentionally has no application tables.
const migrations = [
  `CREATE TABLE tasks (
    id TEXT PRIMARY KEY, topic TEXT NOT NULL,
    created_at INTEGER NOT NULL, lease_until INTEGER NOT NULL,
    owned_count INTEGER NOT NULL, creator TEXT NOT NULL,
    owner_identity TEXT, owner_worker TEXT, owned_at INTEGER,
    data TEXT NOT NULL
  );
  CREATE INDEX tasks_pick ON tasks (topic, created_at, id, lease_until);
  CREATE TABLE pollers (
    topic TEXT NOT NULL, identity TEXT NOT NULL, worker TEXT NOT NULL,
    last_polled_at INTEGER NOT NULL, last_owned_at INTEGER,
    PRIMARY KEY (topic, identity, worker)
  );
  CREATE INDEX pollers_expiry ON pollers (last_polled_at);
  CREATE TABLE declared_topics (
    topic TEXT PRIMARY KEY, declared_by TEXT NOT NULL, declared_at INTEGER NOT NULL
  );
  CREATE TABLE stats_hourly (
    topic TEXT NOT NULL, hour INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT 0, owned INTEGER NOT NULL DEFAULT 0,
    reowned INTEGER NOT NULL DEFAULT 0,
    consumed INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0,
    wait_ms_sum INTEGER NOT NULL DEFAULT 0, wait_ms_max INTEGER NOT NULL DEFAULT 0,
    wait_count INTEGER NOT NULL DEFAULT 0,
    run_ms_sum INTEGER NOT NULL DEFAULT 0, run_ms_max INTEGER NOT NULL DEFAULT 0,
    run_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (topic, hour)
  );
  CREATE INDEX stats_expiry ON stats_hourly (hour);`,
  `CREATE TABLE monitor_snapshots (
    id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL
  );
  CREATE TABLE monitor_snapshot_chunks (
    snapshot_id TEXT NOT NULL, seq INTEGER NOT NULL, data BLOB NOT NULL,
    PRIMARY KEY (snapshot_id, seq)
  );
  CREATE INDEX monitor_snapshots_expiry ON monitor_snapshots (expires_at);`,
  `ALTER TABLE tasks ADD COLUMN origin_id TEXT NOT NULL DEFAULT '';
  ALTER TABLE tasks ADD COLUMN root INTEGER NOT NULL DEFAULT 0;
  UPDATE tasks SET origin_id = id;
  CREATE UNIQUE INDEX tasks_root_origin ON tasks (origin_id) WHERE root = 1;`,
  `CREATE TABLE create_keys (
    creator TEXT NOT NULL, key TEXT NOT NULL,
    origin_id TEXT NOT NULL, created_at INTEGER NOT NULL,
    PRIMARY KEY (creator, key)
  );
  CREATE INDEX create_keys_expiry ON create_keys (created_at);`,
  `ALTER TABLE tasks ADD COLUMN first_owned_at INTEGER;
  ALTER TABLE stats_hourly ADD COLUMN completion_wait_ms_sum INTEGER NOT NULL DEFAULT 0;
  ALTER TABLE stats_hourly ADD COLUMN completion_after_claim_ms_sum INTEGER NOT NULL DEFAULT 0;
  ALTER TABLE stats_hourly ADD COLUMN completion_count INTEGER NOT NULL DEFAULT 0;`,
  `ALTER TABLE pollers ADD COLUMN last_renewed_at INTEGER;
  CREATE INDEX pollers_renewed ON pollers (last_renewed_at, topic)
    WHERE last_renewed_at IS NOT NULL;`,
];

export class DomainObject extends DurableObject<Env> {
  // The cleanup alarm reschedules itself and is never deleted, so once seen
  // it stays set for this object's lifetime.
  private alarmSet = false;
  // Long-poll waiters are transient: they hold no task state. An evicted
  // object drops them, and the Worker answers their failed park calls with an
  // unheld `empty`, so clients poll again.
  private readonly waiting = new Map<string, TopicWaiters>();
  /** Parking limits; fields so tests can lower them. */
  protected maxWaitersPerTopic = MAX_WAITERS_PER_TOPIC;
  protected maxWaitersPerIdentity = MAX_WAITERS_PER_IDENTITY;
  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    void ctx.blockConcurrencyWhile(async () => {
      ctx.storage.transactionSync(() => {
        const sql = ctx.storage.sql;
        sql.exec(
          "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)",
        );
        sql.exec(
          "INSERT INTO schema_version (version) SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM schema_version)",
        );
        const { version } = sql
          .exec<{ version: number }>("SELECT version FROM schema_version")
          .one();
        if (version < 1 || version > migrations.length + 1) {
          throw new Error(`Unsupported domain schema version: ${version}`);
        }
        for (let current = version; current <= migrations.length; current++) {
          sql.exec(migrations[current - 1]!);
          sql.exec("UPDATE schema_version SET version = ?", current + 1);
        }
        // Response streams do not survive object eviction. Discard their
        // immutable projections when a new incarnation starts.
        sql.exec("DELETE FROM monitor_snapshot_chunks");
        sql.exec("DELETE FROM monitor_snapshots");
      });
    });
  }

  async create(
    request: CreateRequest,
    caller: Caller,
  ): Promise<Result<CreateResponse>> {
    const key = request.idempotency_key;
    let inserted = false;
    const result = await this.operation((now) => {
      if (key !== undefined) {
        const existing = this.ctx.storage.sql
          .exec<CreateKeyRow>(
            "SELECT origin_id, created_at FROM create_keys WHERE creator = ? AND key = ?",
            caller.identity,
            key,
          )
          .toArray()[0];
        if (existing && existing.created_at >= now - KEY_RETENTION_MS) {
          return { ok: true, id: existing.origin_id };
        }
      }
      const id = this.insertTask(
        request.topic,
        JSON.stringify(request.data),
        caller,
        now,
      );
      if (key !== undefined) {
        this.ctx.storage.sql.exec(
          `INSERT OR REPLACE INTO create_keys (creator, key, origin_id, created_at)
           VALUES (?, ?, ?, ?)`,
          caller.identity,
          key,
          id,
          now,
        );
      }
      inserted = true;
      return { ok: true, id };
    });
    // A new task is available immediately (lease_until is in the past).
    if (result.ok && inserted) this.notify(request.topic);
    return result;
  }

  /** One atomic claim attempt. The transaction is the only availability authority. */
  private async attemptOwn(
    request: OwnRequest,
    caller: Caller,
  ): Promise<Result<RpcTaskResponse<OwnResponse>>> {
    return this.operation((now) => {
      const topics = ownTopics(request);
      // The covering index yields one candidate per topic. Sort only those
      // candidates, and fetch the payload once the winning ID is known.
      const sql = this.ctx.storage.sql;
      const row = (
        topics.length === 1
          ? sql.exec<TaskRow>(
              `SELECT * FROM tasks WHERE topic = ? AND lease_until <= ?
             ORDER BY created_at, id LIMIT 1`,
              topics[0]!,
              now,
            )
          : sql.exec<TaskRow>(
              `SELECT * FROM tasks WHERE id = (
               SELECT id FROM tasks WHERE id IN (
                 SELECT (SELECT id FROM tasks WHERE topic = selected.value AND lease_until <= ?
                         ORDER BY created_at, id LIMIT 1)
                 FROM json_each(?) AS selected
               ) ORDER BY created_at, id LIMIT 1
             )`,
              now,
              JSON.stringify(topics),
            )
      ).toArray()[0];
      for (const topic of topics)
        this.recordPoll(topic, caller, now, topic === row?.topic);
      if (!row) return failure("empty");
      const next: TaskRow = {
        ...row,
        id: newTaskId(now),
        lease_until: now + request.hold_seconds * 1000,
        owned_count: row.owned_count + 1,
        owner_identity: caller.identity,
        owner_worker: caller.worker,
        owned_at: now,
        first_owned_at: firstOwnedAt(row),
      };
      this.ctx.storage.sql.exec("DELETE FROM tasks WHERE id = ?", row.id);
      this.insertRow(next);
      const wait = now - row.created_at;
      this.recordStats(row.topic, now, {
        owned: 1,
        reowned: row.owned_count > 0 ? 1 : 0,
        ...(row.owned_count === 0
          ? { wait_ms_sum: wait, wait_ms_max: wait, wait_count: 1 }
          : {}),
      });
      return { ok: true, task: task(next, request.domain) };
    });
  }

  /** The earliest future lease on a topic, or undefined if none can expire. */
  private nextLease(topic: string, now: number): number | undefined {
    return (
      this.ctx.storage.sql
        .exec<{ lease_until: number | null }>(
          "SELECT MIN(lease_until) AS lease_until FROM tasks WHERE topic = ? AND lease_until > ?",
          topic,
          now,
        )
        .one().lease_until ?? undefined
    );
  }

  /** Claim a task at once. The Worker drives any wait with `park`. */
  async own(
    request: OwnRequest,
    caller: Caller,
  ): Promise<Result<RpcTaskResponse<OwnResponse>>> {
    const result = await this.attemptOwn(request, caller);
    if (result.ok)
      this.leaseChanged(result.task.topic, result.task.lease_until);
    return result;
  }

  /**
   * Record the poll and wait up to `waitMs` for a task to become available.
   * It never claims: `retry` tells the Worker to make a claim call, so the
   * SQLite transaction stays the only availability authority.
   */
  async park(
    request: OwnRequest,
    caller: Caller,
    waitMs: number,
  ): Promise<ParkResult> {
    const topics = ownTopics(request);
    for (const topic of topics) {
      const state = this.waiting.get(topic);
      if (
        waitMs > 0 &&
        ((state?.waiters.size ?? 0) >= this.maxWaitersPerTopic ||
          (state?.identities.get(caller.identity) ?? 0) >=
            this.maxWaitersPerIdentity)
      ) {
        return "refused";
      }
    }
    // Check all caps before registering the same waiter on each topic.
    const waiter: Waiter = {
      identity: caller.identity,
      worker: caller.worker,
      hintedBy: null,
      wake: null,
    };
    const wKey = workerKey(caller.identity, caller.worker);
    for (const topic of topics) {
      let state = this.waiting.get(topic);
      if (!state) {
        state = {
          waiters: new Set(),
          identities: new Map(),
          workers: new Map(),
          timer: null,
          at: 0,
          checked: Date.now(),
        };
        this.waiting.set(topic, state);
      }
      state.waiters.add(waiter);
      state.identities.set(
        caller.identity,
        (state.identities.get(caller.identity) ?? 0) + 1,
      );
      state.workers.set(wKey, (state.workers.get(wKey) ?? 0) + 1);
    }
    let retry = false;
    try {
      await this.operation((now) => {
        for (const topic of topics) this.recordPoll(topic, caller, now, false);
        return { ok: true };
      });
      // Check availability and arm the lease timer in one synchronous turn
      // after the last await, so no lease can expire between the two.
      const now = Date.now();
      if (topics.some((topic) => this.available(topic, now, 1) > 0)) {
        retry = true;
      } else if (waitMs > 0) {
        for (const topic of topics) this.armLease(topic);
        retry = await park(waiter, Math.min(waitMs, MAX_WAIT_MS));
      }
      return retry ? "retry" : "timeout";
    } finally {
      for (const topic of topics) this.release(topic, waiter, retry);
    }
  }

  /** Available tasks on a topic, counting at most `limit`. */
  private available(topic: string, now: number, limit: number): number {
    return this.ctx.storage.sql
      .exec<{ available: number }>(
        `SELECT COUNT(*) AS available FROM (SELECT 1 FROM tasks
         WHERE topic = ? AND lease_until <= ? LIMIT ?)`,
        topic,
        now,
        limit,
      )
      .one().available;
  }

  /**
   * What a recheck needs about a topic's available tasks: how many leases
   * ended after `since` (never hinted), how many tasks have been available
   * since `stale` or earlier (their hints were lost), and when the newest
   * other task became available. A task becomes available when it is created
   * or when its lease ends, whichever is later; new tasks are written with a
   * lease already in the past.
   */
  private recheck(
    topic: string,
    now: number,
    since: number,
    stale: number,
  ): { expired: number; stale: number; fresh: number | null } {
    return this.ctx.storage.sql
      .exec<{ expired: number; stale: number; fresh: number | null }>(
        `SELECT COALESCE(SUM(lease_until > created_at AND lease_until > ?), 0) AS expired,
           COALESCE(SUM(available_at <= ?), 0) AS stale,
           MIN(CASE WHEN available_at > ? THEN available_at END) AS fresh
         FROM (SELECT created_at, lease_until,
             MAX(created_at, lease_until) AS available_at
           FROM tasks WHERE topic = ? AND lease_until <= ? LIMIT ?)`,
        since,
        stale,
        stale,
        topic,
        now,
        MAX_WAITERS_PER_TOPIC,
      )
      .one();
  }

  /** Remove a finished waiter, passing on a hint it received but did not use. */
  private release(topic: string, waiter: Waiter, used: boolean): void {
    waiter.wake = null;
    const state = this.waiting.get(topic);
    if (!state || !state.waiters.delete(waiter)) return;
    const count = (state.identities.get(waiter.identity) ?? 1) - 1;
    if (count > 0) state.identities.set(waiter.identity, count);
    else state.identities.delete(waiter.identity);
    const wKey = workerKey(waiter.identity, waiter.worker);
    const workerCount = (state.workers.get(wKey) ?? 1) - 1;
    if (workerCount > 0) state.workers.set(wKey, workerCount);
    else state.workers.delete(wKey);
    if (state.waiters.size === 0) {
      if (state.timer !== null) clearTimeout(state.timer);
      this.waiting.delete(topic);
    } else if (waiter.hintedBy === topic && !used) {
      this.notify(topic);
    }
  }

  /**
   * Wake waiters for `count` newly available tasks. One hint per task keeps a
   * burst from waking every waiter; losers wait again for the next hint. A
   * hint to a waiter whose Worker is gone is lost, so any delivered hint arms
   * a recheck for a task that is still available a window later.
   */
  private notify(topic: string, count = 1): void {
    const state = this.waiting.get(topic);
    if (!state) return;
    let delivered = false;
    for (const waiter of state.waiters) {
      if (count <= 0) break;
      if (waiter.hintedBy) continue;
      waiter.hintedBy = topic;
      waiter.wake?.();
      delivered = true;
      count--;
    }
    if (delivered) {
      this.scheduleLease(topic, state, Date.now() + HINT_RECHECK_MS);
    }
  }

  /** Arm the topic's lease timer if none is armed. */
  private armLease(topic: string): void {
    const state = this.waiting.get(topic);
    if (!state || state.timer !== null) return;
    this.scheduleLease(topic, state, this.nextLease(topic, Date.now()));
  }

  /** A lease on `topic` now ends at `leaseUntil`; fire no later than that. */
  private leaseChanged(topic: string, leaseUntil: number): void {
    const state = this.waiting.get(topic);
    if (state) this.scheduleLease(topic, state, leaseUntil);
  }

  private scheduleLease(
    topic: string,
    state: TopicWaiters,
    at: number | undefined,
  ): void {
    if (at === undefined || (state.timer !== null && state.at <= at)) return;
    if (state.timer !== null) clearTimeout(state.timer);
    state.at = at;
    state.timer = setTimeout(
      () => this.leaseExpired(topic, state),
      Math.max(0, at - Date.now()),
    );
  }

  /**
   * One timer per topic replaces a timer per waiter: at a lease expiry, hint
   * one waiter per lease that ended since the last check (a Create hints its
   * own task). A task that has stayed available for a whole recheck window
   * lost its hint to a gone Worker, and the next waiters may be gone too, so
   * every waiter is woken rather than one more per window.
   */
  private leaseExpired(topic: string, state: TopicWaiters): void {
    state.timer = null;
    if (this.waiting.get(topic) !== state) return;
    const now = Date.now();
    const since = state.checked;
    state.checked = now;
    try {
      const due = this.recheck(topic, now, since, now - HINT_RECHECK_MS);
      this.notify(topic, due.stale > 0 ? state.waiters.size : due.expired);
      this.scheduleLease(topic, state, this.nextLease(topic, now));
      // A task whose claim may still be in flight is checked once its
      // window has passed.
      if (due.fresh !== null) {
        this.scheduleLease(topic, state, due.fresh + HINT_RECHECK_MS);
      }
    } catch (error) {
      // Without the counts, let every waiter retry its own claim.
      console.error({ event: "lease_timer", topic, error: String(error) });
      this.notify(topic, state.waiters.size);
    }
  }

  async renew(
    request: RenewRequest,
    caller: Caller,
  ): Promise<Result<RpcTaskResponse<RenewResponse>>> {
    const result = await this.operation((now) => {
      const row = this.findTask(request.topic, request.id);
      if (!row) return failure("not_found");
      if (!caller.operator && row.owner_identity !== caller.identity) {
        return failure("forbidden");
      }
      row.lease_until = now + request.hold_seconds * 1000;
      this.ctx.storage.sql.exec(
        "UPDATE tasks SET lease_until = ? WHERE id = ? AND topic = ?",
        row.lease_until,
        request.id,
        request.topic,
      );
      if (
        row.owner_identity !== null &&
        row.owner_identity === caller.identity &&
        row.owner_worker !== null &&
        row.owned_at !== null
      ) {
        this.recordRenewal(
          request.topic,
          row.owner_identity,
          row.owner_worker,
          row.owned_at,
          now,
        );
      }
      return { ok: true, task: task(row, request.domain) };
    });
    // A renewal can shorten a lease; keep the topic's expiry timer early enough.
    if (result.ok) this.leaseChanged(request.topic, result.task.lease_until);
    return result;
  }

  async read(
    request: ReadRequest,
    caller: Caller,
  ): Promise<Result<RpcTaskResponse<ReadResponse>>> {
    void caller; // Domain and request-topic grants were checked by the Worker.
    return this.operation(() => {
      const row = this.findTask(request.topic, request.id);
      return row
        ? { ok: true, task: task(row, request.domain) }
        : failure("not_found");
    });
  }

  async delete(
    request: DeleteRequest,
    caller: Caller,
  ): Promise<Result<DeleteResponse>> {
    return this.operation((now) => {
      const row = this.findTask(request.topic, request.id);
      if (!row) return failure("not_found");
      if (
        !caller.operator &&
        row.owner_identity !== caller.identity &&
        !(row.owner_identity === null && row.creator === caller.identity)
      ) {
        return failure("forbidden");
      }
      if (
        request.lease_before !== undefined &&
        row.lease_until >= request.lease_before
      ) {
        return failure(
          "forbidden",
          "Task lease is newer than the deletion cutoff",
        );
      }
      this.ctx.storage.sql.exec("DELETE FROM tasks WHERE id = ?", row.id);
      this.recordStats(row.topic, now, { deleted: 1 });
      return { ok: true };
    });
  }

  async cancel(
    request: CancelRequest,
    caller: Caller,
  ): Promise<Result<CancelResponse>> {
    return this.operation((now) => {
      const row = this.ctx.storage.sql
        .exec<Pick<TaskRow, "id" | "creator">>(
          "SELECT id, creator FROM tasks WHERE origin_id = ? AND topic = ? AND root = 1",
          request.origin_id,
          request.topic,
        )
        .toArray()[0];
      if (!row) return failure("not_found");
      if (!caller.operator && row.creator !== caller.identity) {
        return failure("forbidden");
      }
      this.ctx.storage.sql.exec("DELETE FROM tasks WHERE id = ?", row.id);
      this.recordStats(request.topic, now, { deleted: 1 });
      return { ok: true };
    });
  }

  async consume(
    request: ConsumeRequest,
    caller: Caller,
  ): Promise<Result<ConsumeResponse>> {
    const result = await this.operation((now) => {
      const row = this.findTask(request.topic, request.id);
      if (!row) return failure("not_found");
      if (!caller.operator && row.owner_identity !== caller.identity) {
        return failure("forbidden");
      }
      // Check every target before retiring the source or posting any successor.
      if (
        !caller.operator &&
        request.tasks.some(
          (target) => !allows(caller.scopes, "create", target.topic),
        )
      ) {
        return failure("forbidden");
      }
      this.ctx.storage.sql.exec("DELETE FROM tasks WHERE id = ?", row.id);
      const ids = request.tasks.map((target) =>
        this.insertTask(
          target.topic,
          JSON.stringify(target.data),
          caller,
          now,
          row.origin_id,
        ),
      ) as ConsumeResponse["ids"];
      const run = row.owned_at === null ? null : now - row.owned_at;
      const firstClaim = firstOwnedAt(row);
      this.recordStats(row.topic, now, {
        consumed: 1,
        ...(run === null
          ? {}
          : { run_ms_sum: run, run_ms_max: run, run_count: 1 }),
        ...(firstClaim !== null &&
        row.created_at <= firstClaim &&
        firstClaim <= now
          ? {
              completion_wait_ms_sum: firstClaim - row.created_at,
              completion_after_claim_ms_sum: now - firstClaim,
              completion_count: 1,
            }
          : {}),
      });
      return { ok: true, ids };
    });
    // Successors are available immediately; wake one waiter per successor topic.
    if (result.ok) {
      const perTopic = new Map<string, number>();
      for (const target of request.tasks) {
        perTopic.set(target.topic, (perTopic.get(target.topic) ?? 0) + 1);
      }
      for (const [topic, count] of perTopic) this.notify(topic, count);
    }
    return result;
  }

  async topicsList(
    request: TopicsListRequest,
    caller: Caller,
  ): Promise<Result<TopicsListResponse>> {
    return this.operation((now) => {
      const cutoff = now - POLLER_RETENTION_MS;
      const topics = this.ctx.storage.sql
        .exec<TopicRow>(topicQuery, cutoff, cutoff, now, now, now)
        .toArray()
        .filter(
          (row) =>
            (caller.operator || allows(caller.scopes, "read", row.topic)) &&
            (request.glob === undefined || matches(request.glob, row.topic)),
        )
        .map((row) => ({
          ...row,
          declared: row.declared === 1,
          active_waiters: this.activeWaiters(row.topic),
        }));
      return { ok: true, topics };
    });
  }

  async tasksList(
    request: TasksListRequest,
    caller: Caller,
  ): Promise<Result<TasksListResponse>> {
    void caller;
    return this.operation((now) => {
      const cursor =
        request.cursor === undefined ? undefined : decodeCursor(request.cursor);
      if (cursor === null) return failure("invalid", "Malformed cursor");
      const rows = cursor
        ? this.ctx.storage.sql
            .exec<TaskMetadataRow>(
              `SELECT ${metadataColumns} FROM tasks WHERE topic = ? AND (created_at, id) > (?, ?)
               ORDER BY created_at, id LIMIT ?`,
              request.topic,
              cursor.created_at,
              cursor.id,
              PAGE_SIZE + 1,
            )
            .toArray()
        : this.ctx.storage.sql
            .exec<TaskMetadataRow>(
              `SELECT ${metadataColumns} FROM tasks WHERE topic = ? ORDER BY created_at, id LIMIT ?`,
              request.topic,
              PAGE_SIZE + 1,
            )
            .toArray();
      const page = rows.slice(0, PAGE_SIZE);
      const last = page[page.length - 1];
      return {
        ok: true,
        tasks: page.map((row) => summary(row, now)),
        ...(rows.length > PAGE_SIZE && last
          ? { cursor: encodeCursor(last.created_at, last.id) }
          : {}),
      };
    });
  }

  async topicPollers(
    request: TopicPollersRequest,
    caller: Caller,
  ): Promise<Result<TopicPollersResponse>> {
    void caller;
    return this.operation((now) => {
      const cutoff = now - POLLER_RETENTION_MS;
      return {
        ok: true,
        pollers: this.ctx.storage.sql
          .exec<PollerRow>(pollerQuery, request.topic, cutoff, cutoff)
          .toArray()
          .map((row) => this.pollerEntry(request.topic, row)),
      };
    });
  }

  async topicDeclare(
    request: TopicDeclareRequest,
    caller: Caller,
  ): Promise<Result<TopicDeclareResponse>> {
    return this.operation((now) => {
      if (!caller.operator) return failure("forbidden");
      if (request.declared) {
        this.ctx.storage.sql.exec(
          `INSERT INTO declared_topics (topic, declared_by, declared_at) VALUES (?, ?, ?)
           ON CONFLICT(topic) DO NOTHING`,
          request.topic,
          caller.identity,
          now,
        );
      } else {
        this.ctx.storage.sql.exec(
          "DELETE FROM declared_topics WHERE topic = ?",
          request.topic,
        );
      }
      return { ok: true };
    });
  }

  async monitorSnapshot(
    request: MonitorSnapshotRequest,
    caller: Caller,
  ): Promise<Response> {
    const now = Date.now();
    const snapshot = this.ctx.storage.transactionSync(() => {
      this.expireSnapshots(now);
      const count = this.ctx.storage.sql
        .exec<{ count: number }>(
          "SELECT COUNT(*) AS count FROM monitor_snapshots",
        )
        .one().count;
      if (count >= SNAPSHOT_LIMIT) return null;
      const id = crypto.randomUUID();
      const expiresAt = now + SNAPSHOT_TTL;
      this.ctx.storage.sql.exec(
        "INSERT INTO monitor_snapshots (id, expires_at) VALUES (?, ?)",
        id,
        expiresAt,
      );
      const writer = new SnapshotWriter(this.ctx.storage.sql, id);
      this.writeSnapshot(writer, request, caller, now);
      return { id, expiresAt, chunks: writer.finish() };
    });
    if (snapshot === null) {
      // A capacity failure is operational, like an unavailable backend. Never
      // return a successful but silently incomplete snapshot.
      return new Response("Snapshot capacity is busy", {
        status: 503,
        headers: { "Retry-After": "5", "Cache-Control": "no-store" },
      });
    }
    try {
      const alarm = await this.ctx.storage.getAlarm();
      if (alarm === null || alarm > snapshot.expiresAt) {
        await this.ctx.storage.setAlarm(snapshot.expiresAt);
      }
    } catch (error) {
      this.discardSnapshot(snapshot.id);
      throw error;
    }
    return this.snapshotResponse(snapshot);
  }

  private writeSnapshot(
    writer: SnapshotWriter,
    request: MonitorSnapshotRequest,
    caller: Caller,
    now: number,
  ): void {
    const visible = (topic: string) =>
      caller.operator ||
      allows(caller.scopes, "read", topic) ||
      allows(caller.scopes, "own", topic);
    const sql = this.ctx.storage.sql;
    writer.write(
      `{"ok":true,"domain":${JSON.stringify(request.domain)},"generated_at":${now},"topics":[`,
    );
    const cutoff = now - POLLER_RETENTION_MS;
    let comma = false;
    for (const row of sql.exec<TopicRow>(
      topicQuery,
      cutoff,
      cutoff,
      now,
      now,
      now,
    )) {
      if (!visible(row.topic)) continue;
      if (comma) writer.write(",");
      comma = true;
      const topic = {
        ...row,
        declared: row.declared === 1,
        active_waiters: this.activeWaiters(row.topic),
      };
      writer.write(JSON.stringify(topic).slice(0, -1) + ',"pollers":[');
      let pollerComma = false;
      for (const poller of sql.exec<PollerRow>(
        pollerQuery,
        row.topic,
        cutoff,
        cutoff,
      )) {
        if (pollerComma) writer.write(",");
        pollerComma = true;
        writer.write(JSON.stringify(this.pollerEntry(row.topic, poller)));
      }
      const tasks = sql
        .exec<TaskMetadataRow>(
          `SELECT ${metadataColumns} FROM tasks WHERE topic = ?
         ORDER BY created_at, id LIMIT 101`,
          row.topic,
        )
        .toArray();
      writer.write('],"tasks":');
      writer.write(
        JSON.stringify(tasks.slice(0, 100).map((task) => summary(task, now))),
      );
      writer.write(tasks.length > 100 ? ',"truncated":true}' : "}");
    }
    writer.write('],"stats":[');
    comma = false;
    const hour = Math.floor(now / HOUR) * HOUR;
    const since = hour - ((request.hours ?? 24) - 1) * HOUR;
    for (const stored of sql.exec<StatsRow>(
      `SELECT * FROM stats_hourly WHERE hour >= ? AND hour <= ? ORDER BY topic, hour`,
      since,
      hour,
    )) {
      if (!visible(stored.topic)) continue;
      if (comma) writer.write(",");
      comma = true;
      const {
        completion_wait_ms_sum,
        completion_after_claim_ms_sum,
        completion_count,
        ...stats
      } = stored;
      const row: HourlyStats = stats;
      if (completion_count > 0) {
        row.completion_latency = {
          wait_ms_sum: completion_wait_ms_sum,
          after_claim_ms_sum: completion_after_claim_ms_sum,
          count: completion_count,
        };
      }
      writer.write(JSON.stringify(row));
    }
    writer.write("]}");
  }

  private snapshotResponse(snapshot: Snapshot): Response {
    let sequence = 0;
    let closed = false;
    const cleanup = () => {
      if (closed) return;
      closed = true;
      this.discardSnapshot(snapshot.id);
    };
    const body = new ReadableStream(
      {
        type: "bytes",
        pull: (controller) => {
          if (closed) return;
          try {
            if (Date.now() >= snapshot.expiresAt)
              throw new Error("Expired snapshot");
            const row = this.ctx.storage.sql
              .exec<{ seq: number; data: ArrayBuffer }>(
                `SELECT seq, data FROM monitor_snapshot_chunks
                 WHERE snapshot_id = ? AND seq = ?`,
                snapshot.id,
                sequence,
              )
              .toArray()[0];
            if (
              !row ||
              row.seq !== sequence ||
              !(row.data instanceof ArrayBuffer) ||
              row.data.byteLength === 0 ||
              row.data.byteLength > SNAPSHOT_CHUNK_BYTES
            ) {
              throw new Error("Incomplete snapshot");
            }
            controller.enqueue(new Uint8Array(row.data));
            if (++sequence === snapshot.chunks) {
              cleanup();
              controller.close();
            }
          } catch {
            try {
              cleanup();
            } catch {
              // Expiry also cleans up abandoned projections after storage errors.
            }
            console.log({
              event: "stream_error",
              operation: "monitor.snapshot",
            });
            controller.error(new Error("Internal server error"));
          }
        },
        cancel: () => cleanup(),
      },
      { highWaterMark: 0 },
    );
    return new Response(body, {
      headers: {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
      },
    });
  }

  private discardSnapshot(id: string): void {
    this.ctx.storage.transactionSync(() => {
      this.ctx.storage.sql.exec(
        "DELETE FROM monitor_snapshot_chunks WHERE snapshot_id = ?",
        id,
      );
      this.ctx.storage.sql.exec(
        "DELETE FROM monitor_snapshots WHERE id = ?",
        id,
      );
    });
  }

  private expireSnapshots(now: number): void {
    this.ctx.storage.sql.exec(
      `DELETE FROM monitor_snapshot_chunks WHERE snapshot_id IN
       (SELECT id FROM monitor_snapshots WHERE expires_at <= ?)`,
      now,
    );
    this.ctx.storage.sql.exec(
      "DELETE FROM monitor_snapshots WHERE expires_at <= ?",
      now,
    );
  }

  async alarm(): Promise<void> {
    const now = Date.now();
    this.ctx.storage.transactionSync(() => {
      this.expireSnapshots(now);
      this.ctx.storage.sql.exec(
        "DELETE FROM create_keys WHERE created_at < ?",
        now - KEY_RETENTION_MS,
      );
      const pollerCutoff = now - POLLER_RETENTION_MS;
      this.ctx.storage.sql.exec(
        "DELETE FROM pollers WHERE last_polled_at < ? AND (last_renewed_at IS NULL OR last_renewed_at < ?)",
        pollerCutoff,
        pollerCutoff,
      );
      this.ctx.storage.sql.exec(
        "DELETE FROM stats_hourly WHERE hour < ?",
        now - 30 * DAY,
      );
    });
    const snapshot = this.ctx.storage.sql
      .exec<{ expires_at: number | null }>(
        "SELECT MIN(expires_at) AS expires_at FROM monitor_snapshots",
      )
      .one().expires_at;
    await this.ctx.storage.setAlarm(Math.min(now + DAY, snapshot ?? Infinity));
  }

  /** No await may separate the reads, checks, and writes of an operation. */
  private async operation<T extends { ok: true }>(
    body: (now: number) => Result<T>,
  ): Promise<Result<T>> {
    const now = Date.now();
    const result = this.ctx.storage.transactionSync(() => body(now));
    // Alarms use the asynchronous storage API, after the operation commits.
    // Refusals leave storage unchanged; empty Own still records activity.
    if (!this.alarmSet && (result.ok || result.error.code === "empty")) {
      if ((await this.ctx.storage.getAlarm()) === null) {
        await this.ctx.storage.setAlarm(now + DAY);
      }
      this.alarmSet = true;
    }
    return result;
  }

  /**
   * Upsert the caller's poller row. An empty poll writes nothing unless the
   * row is a minute old, so idle workers do not commit storage on every poll.
   */
  private recordPoll(
    topic: string,
    caller: Caller,
    now: number,
    owned: boolean,
  ): void {
    this.ctx.storage.sql.exec(
      `INSERT INTO pollers (topic, identity, worker, last_polled_at, last_owned_at)
       VALUES (?, ?, ?, ?, ?) ON CONFLICT(topic, identity, worker) DO UPDATE SET
       last_polled_at = excluded.last_polled_at,
       last_owned_at = COALESCE(excluded.last_owned_at, pollers.last_owned_at)
       WHERE excluded.last_owned_at IS NOT NULL
         OR pollers.last_polled_at <= excluded.last_polled_at - ?`,
      topic,
      caller.identity,
      caller.worker,
      now,
      owned ? now : null,
      POLLER_REFRESH_MS,
    );
  }

  private recordRenewal(
    topic: string,
    identity: string,
    worker: string,
    ownedAt: number,
    now: number,
  ): void {
    this.ctx.storage.sql.exec(
      `INSERT INTO pollers (topic, identity, worker, last_polled_at, last_owned_at, last_renewed_at)
       VALUES (?, ?, ?, ?, ?, ?)
       ON CONFLICT(topic, identity, worker) DO UPDATE SET
       last_renewed_at = excluded.last_renewed_at`,
      topic,
      identity,
      worker,
      ownedAt,
      ownedAt,
      now,
    );
  }

  private activeWaiters(topic: string): number {
    return this.waiting.get(topic)?.waiters.size ?? 0;
  }

  private pollerEntry(topic: string, row: PollerRow): Poller {
    const state = this.waiting.get(topic);
    const active =
      (state?.workers.get(workerKey(row.identity, row.worker)) ?? 0) > 0;
    return { ...row, active };
  }

  private findTask(topic: string, id: string): TaskRow | undefined {
    return this.ctx.storage.sql
      .exec<TaskRow>(
        "SELECT * FROM tasks WHERE id = ? AND topic = ?",
        id,
        topic,
      )
      .toArray()[0];
  }

  private insertTask(
    topic: string,
    data: string,
    caller: Caller,
    now: number,
    originId?: string,
  ): string {
    const id = newTaskId(now);
    this.insertRow({
      id,
      origin_id: originId ?? id,
      root: originId === undefined ? 1 : 0,
      topic,
      data,
      created_at: now,
      lease_until: now - 5000,
      owned_count: 0,
      creator: caller.identity,
      owner_identity: null,
      owner_worker: null,
      owned_at: null,
      first_owned_at: null,
    });
    this.recordStats(topic, now, { created: 1 });
    return id;
  }

  private insertRow(row: TaskRow): void {
    this.ctx.storage.sql.exec(
      `INSERT INTO tasks (id, origin_id, root, topic, created_at, lease_until, owned_count, creator,
       owner_identity, owner_worker, owned_at, first_owned_at, data)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      row.id,
      row.origin_id,
      row.root,
      row.topic,
      row.created_at,
      row.lease_until,
      row.owned_count,
      row.creator,
      row.owner_identity,
      row.owner_worker,
      row.owned_at,
      row.first_owned_at,
      row.data,
    );
  }

  private recordStats(
    topic: string,
    now: number,
    increment: StatsIncrement,
  ): void {
    this.ctx.storage.sql.exec(
      `INSERT INTO stats_hourly (
        topic, hour, created, owned, reowned, consumed, deleted,
        wait_ms_sum, wait_ms_max, wait_count, run_ms_sum, run_ms_max, run_count,
        completion_wait_ms_sum, completion_after_claim_ms_sum, completion_count
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(topic, hour) DO UPDATE SET
        created = created + excluded.created, owned = owned + excluded.owned,
        reowned = reowned + excluded.reowned,
        consumed = consumed + excluded.consumed, deleted = deleted + excluded.deleted,
        wait_ms_sum = wait_ms_sum + excluded.wait_ms_sum,
        wait_ms_max = MAX(wait_ms_max, excluded.wait_ms_max), wait_count = wait_count + excluded.wait_count,
        run_ms_sum = run_ms_sum + excluded.run_ms_sum,
        run_ms_max = MAX(run_ms_max, excluded.run_ms_max), run_count = run_count + excluded.run_count,
        completion_wait_ms_sum = completion_wait_ms_sum + excluded.completion_wait_ms_sum,
        completion_after_claim_ms_sum = completion_after_claim_ms_sum + excluded.completion_after_claim_ms_sum,
        completion_count = completion_count + excluded.completion_count`,
      topic,
      Math.floor(now / HOUR) * HOUR,
      increment.created ?? 0,
      increment.owned ?? 0,
      increment.reowned ?? 0,
      increment.consumed ?? 0,
      increment.deleted ?? 0,
      increment.wait_ms_sum ?? 0,
      increment.wait_ms_max ?? 0,
      increment.wait_count ?? 0,
      increment.run_ms_sum ?? 0,
      increment.run_ms_max ?? 0,
      increment.run_count ?? 0,
      increment.completion_wait_ms_sum ?? 0,
      increment.completion_after_claim_ms_sum ?? 0,
      increment.completion_count ?? 0,
    );
  }
}

function firstOwnedAt(row: TaskRow): number | null {
  // Keep a separate timestamp only after the first and latest claims diverge.
  return row.first_owned_at ?? (row.owned_count === 1 ? row.owned_at : null);
}

function taskFields(row: TaskMetadataRow): Omit<TaskSummary, "state"> {
  return {
    id: row.id,
    origin_id: row.origin_id,
    created_at: row.created_at,
    lease_until: row.lease_until,
    owned_count: row.owned_count,
    creator: row.creator,
    owner:
      row.owner_identity === null
        ? null
        : { identity: row.owner_identity, worker: row.owner_worker! },
    owned_at: row.owned_at,
  };
}

function summary(row: TaskMetadataRow, now: number): TaskSummary {
  return {
    ...taskFields(row),
    state: row.lease_until <= now ? "available" : "held",
  };
}

function task(row: TaskRow, domain: string): Task {
  return {
    ...taskFields(row),
    domain,
    topic: row.topic,
    data: JSON.parse(row.data) as Task["data"],
  };
}
