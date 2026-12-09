// The shapes that the API sends. See backend/app/schemas/api.py.

export type State =
  | "current"
  | "possible"
  | "past"
  | "planned"
  | "disputed"
  | "rejected"
  | "merged";

export type Page<T> = { items: T[]; total: number; limit: number; offset: number };

export type Source = { id: string; type: string; name: string; trust_score: number };

export type Entity = { id: string; name: string; type: string; aliases: string[] };

export type Memory = {
  id: string;
  entity_id: string;
  entity: string;
  predicate: string;
  value: string;
  object_entity_id: string | null;
  negated: boolean;
  context: Record<string, string>;
  status: string;
  state: State;
  valid_from: string;
  valid_from_latest: string;
  precision: string | null;
  assumed_start: boolean;
  valid_to: string | null;
  recorded_at: string;
  confidence: number;
  source: Source;
  raw_text: string;
};

export type Decision = {
  id: string;
  memory_id: string;
  summary: string;
  candidate_memory_ids: string[];
  action: string;
  method: "rule" | "llm" | "human";
  explanation: string;
  signals: Record<string, unknown>;
  created_at: string;
};

export type MemoryDetail = {
  memory: Memory;
  edges: { from_memory_id: string; to_memory_id: string; type: string }[];
  decisions: Decision[];
};

export type FactNow = {
  memory_id: string;
  predicate: string;
  value: string;
  negated: boolean;
  context: Record<string, string>;
  certainty: "definite" | "possible";
  disputed: boolean;
  start: string;
  end: string | null;
  assumed_start: boolean;
  source: string;
};

export type Period = {
  memory_id: string;
  value: string;
  negated: boolean;
  start: string;
  start_latest: string;
  precision: string | null;
  assumed_start: boolean;
  end: string | null;
  end_latest: string | null;
  state: "past" | "present" | "future" | "disputed";
  current_confidence: number;
  source: string;
  raw_text: string;
};

export type Timeline = { predicate: string; context: Record<string, string>; periods: Period[] };
export type EntityTimeline = { entity: Entity; timelines: Timeline[] };

export type GraphEntity = {
  id: string;
  name: string;
  type: string;
  retired: boolean;
  affected: boolean;
};
export type GraphEdge = { source: string; target: string; type: string };
export type Graph = {
  entities: GraphEntity[];
  memories: Memory[];
  edges: GraphEdge[];
  truncated: boolean;
};

export type Conflict = {
  memory: Memory;
  existing: Memory[];
  explanation: string;
  version: string;
  flagged: boolean;
};

export type Fact = {
  subject_name: string;
  predicate: string;
  object_value: string;
  negated: boolean;
  action: string | null;
  explanation: string | null;
  memory_id: string | null;
};

export type Citation = {
  number: number;
  memory_ids: string[];
  entity: string;
  predicate: string;
  value: string;
  negated: boolean;
  context: Record<string, string>;
  present: boolean;
  planned: boolean;
  possible: boolean;
  disputed: boolean;
  start: string;
  precision: string | null;
  assumed_start: boolean;
  end: string | null;
  source: string;
  path: string[];
};

export type QueryAnswer = {
  text: string;
  status: "answered" | "unknown" | "unclear_time";
  method: "llm" | "template" | "none";
  citations: Citation[];
  notes: string[];
};

export type Health = { database: string; pgvector: string };

// --- Accounts (S1) ---

export type Role = "owner" | "admin" | "member";

export type WorkspaceInfo = { id: string; name: string; role: Role };

export type Me = {
  user: { id: string; email: string; name: string };
  workspaces: WorkspaceInfo[];
};

export type Member = { user_id: string; email: string; name: string; role: Role };

export type ApiKey = {
  id: string;
  name: string;
  prefix: string;
  scope: "read" | "write";
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
};

export type NewApiKey = ApiKey & { key: string };

// --- Billing (S3) ---

export type Plan = {
  name: "free" | "pro" | "team";
  title: string;
  price_inr: number;
  ingests: number | null;
  queries: number | null;
  llm_tokens: number | null;
  memories: number | null;
  members: number | null;
  per_minute: number;
};

export type Usage = {
  what: "ingests" | "queries" | "llm_tokens" | "memories" | "members";
  used: number;
  limit: number | null;
  monthly: boolean;
};

export type Billing = {
  plan: Plan;
  status: string | null;
  current_period_end: string | null;
  usage: Usage[];
  plans: Plan[];
  payments_enabled: boolean;
};
