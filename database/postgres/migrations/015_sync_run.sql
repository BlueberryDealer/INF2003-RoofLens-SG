-- 015: a log of Postgres -> MongoDB sync runs
--
-- Each run gets a run_id, which is written into every MongoDB document it
-- produces as sync.source_version (consistency rule 4). Documents left with an
-- older version after a successful run are stale and get deleted. The log also
-- records what each run did, for reconciliation (rule 7).

BEGIN;

CREATE TABLE gold.sync_run (
    run_id            SERIAL PRIMARY KEY,
    started_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at       TIMESTAMPTZ,
    status            TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'succeeded', 'failed')),
    collections       TEXT[] NOT NULL,
    docs_written      JSONB,          -- {"block_profiles": 10022, ...}
    docs_deleted      JSONB,          -- stale documents removed per collection
    error             TEXT,
    CHECK ((status = 'running') = (finished_at IS NULL))
);

COMMIT;
