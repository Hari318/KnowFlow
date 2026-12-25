CREATE TABLE ai_usage (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    feature       VARCHAR(50)  NOT NULL,
    model         VARCHAR(100) NOT NULL,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms    INTEGER NOT NULL DEFAULT 0,
    cost_usd      NUMERIC(12, 6),            -- NULL when we don't know the model's price
    success       BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX idx_ai_usage_created_at ON ai_usage (created_at);