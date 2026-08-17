-- =============================================================
-- apis-agent PostgreSQL Schema
-- Database: apis_agent
-- =============================================================

-- LangGraph tables are created automatically by the framework using:
--   await checkpointer.setup()  -> creates langgraph_checkpoints and related tables
--   await store.setup()         -> creates langgraph_store and related tables

-- =============================================================
-- 1. Session message table
--    Complete conversation history is managed by the LangGraph checkpointer.
--    This table supports fast listing, searching, and exporting.
-- =============================================================
CREATE TABLE IF NOT EXISTS agentx_session (
    id              BIGSERIAL PRIMARY KEY,
    session_id      VARCHAR(64)  NOT NULL,
    user_id         VARCHAR(64)  NOT NULL DEFAULT '',
    title           VARCHAR(100),
    question        TEXT,
    answer          TEXT,
    thinking        TEXT,
    tools           VARCHAR(500),
    reference       TEXT,
    recommend       VARCHAR(1000),
    agent_type      VARCHAR(64),
    fileid          VARCHAR(255),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_session_session_id ON agentx_session(session_id);
CREATE INDEX idx_session_user_id ON agentx_session(user_id);
CREATE INDEX idx_session_created_at ON agentx_session(created_at DESC);

COMMENT ON TABLE agentx_session IS 'Session message table. Complete history is managed by the LangGraph checkpointer';
COMMENT ON COLUMN agentx_session.session_id IS 'Unique session identifier corresponding to the LangGraph thread_id';
COMMENT ON COLUMN agentx_session.user_id IS 'User ID reserved for multi-tenant isolation';


-- =============================================================
-- 2. File metadata table
-- =============================================================
CREATE TABLE IF NOT EXISTS agentx_file (
    id              BIGSERIAL PRIMARY KEY,
    file_id         VARCHAR(64)  NOT NULL,
    file_name       VARCHAR(500) NOT NULL,
    title           VARCHAR(500),
    tags            VARCHAR(1000),
    file_type       VARCHAR(50),
    file_size       BIGINT,
    file_hash       VARCHAR(64),
    minio_path      VARCHAR(1000),
    storage_path    VARCHAR(1000),
    extracted_text  TEXT,
    status          VARCHAR(20)  NOT NULL DEFAULT 'PENDING',
    enabled         BOOLEAN      NOT NULL DEFAULT FALSE,
    embed           BOOLEAN      NOT NULL DEFAULT FALSE,
    error_msg       TEXT,
    chunk_count     INT          NOT NULL DEFAULT 0,
    vector_count    INT          NOT NULL DEFAULT 0,
    vector_sync_status VARCHAR(32) NOT NULL DEFAULT 'pending',
    embedding_model_version VARCHAR(100),
    version         INT          NOT NULL DEFAULT 1,
    session_id      VARCHAR(64),
    user_id         VARCHAR(64)  NOT NULL DEFAULT '',
    deleted_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX uk_file_file_id ON agentx_file(file_id);
CREATE INDEX idx_file_session_id ON agentx_file(session_id);
CREATE INDEX idx_file_status ON agentx_file(status);
CREATE INDEX idx_file_enabled_status ON agentx_file(enabled, status);
CREATE INDEX idx_file_user_id ON agentx_file(user_id, created_at DESC);

COMMENT ON TABLE agentx_file IS 'File metadata table';


-- =============================================================
-- 3. Presentation instance table
-- =============================================================
CREATE TABLE IF NOT EXISTS agentx_ppt_inst (
    id              BIGSERIAL PRIMARY KEY,
    inst_id         VARCHAR(64)  NOT NULL,
    session_id      VARCHAR(64),
    user_id         VARCHAR(64)  NOT NULL DEFAULT '',
    template_code   VARCHAR(50),
    status          VARCHAR(32)  NOT NULL DEFAULT 'INIT',
    query           TEXT,
    requirement     TEXT,
    search_info     TEXT,
    outline         TEXT,
    ppt_schema      JSONB        DEFAULT '{}',
    file_url        VARCHAR(1000),
    error_msg       TEXT,
    snapshot_json   JSONB        DEFAULT '{}',
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX uk_ppt_inst_id ON agentx_ppt_inst(inst_id);
CREATE INDEX idx_ppt_session_id ON agentx_ppt_inst(session_id);
CREATE INDEX idx_ppt_status ON agentx_ppt_inst(status);

COMMENT ON TABLE agentx_ppt_inst IS 'Presentation generation instance table';


-- =============================================================
-- 4. Presentation template table
-- =============================================================
CREATE TABLE IF NOT EXISTS agentx_ppt_template (
    id              BIGSERIAL PRIMARY KEY,
    template_code   VARCHAR(50)  NOT NULL,
    template_name   VARCHAR(100) NOT NULL,
    template_desc   TEXT,
    template_schema JSONB        NOT NULL DEFAULT '{}',
    file_path       VARCHAR(500) NOT NULL,
    style_tags      VARCHAR(200),
    slide_count     INT,
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX uk_ppt_tpl_code ON agentx_ppt_template(template_code);

COMMENT ON TABLE agentx_ppt_template IS 'Presentation template table';


-- =============================================================
-- 5. Skills registry table
-- =============================================================
CREATE TABLE IF NOT EXISTS agentx_skill (
    id              BIGSERIAL PRIMARY KEY,
    name            VARCHAR(100) NOT NULL,
    skill_path      VARCHAR(500) NOT NULL,
    description     VARCHAR(500),
    enabled         BOOLEAN      NOT NULL DEFAULT TRUE,
    version         VARCHAR(20)  DEFAULT '1.0.0',
    author          VARCHAR(100),
    file_name       VARCHAR(200),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX uk_skill_name ON agentx_skill(name);

COMMENT ON TABLE agentx_skill IS 'Skills registry table';


-- =============================================================
-- 6. User feedback table
-- =============================================================
CREATE TABLE IF NOT EXISTS agentx_feedback (
    id              BIGSERIAL PRIMARY KEY,
    session_id      VARCHAR(64)  NOT NULL,
    user_id         VARCHAR(64)  NOT NULL DEFAULT '',
    rating          SMALLINT     NOT NULL,
    comment         TEXT,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_feedback_session_id ON agentx_feedback(session_id);
CREATE INDEX idx_feedback_user_id ON agentx_feedback(user_id, created_at DESC);

COMMENT ON TABLE agentx_feedback IS 'User feedback table';


-- =============================================================
-- 7. User table
-- =============================================================
CREATE TABLE IF NOT EXISTS agentx_user (
    id              BIGSERIAL PRIMARY KEY,
    user_id         VARCHAR(64)  NOT NULL,
    username        VARCHAR(50)  NOT NULL,
    password_hash   VARCHAR(128) NOT NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX uk_user_user_id ON agentx_user(user_id);
CREATE UNIQUE INDEX uk_user_username ON agentx_user(username);


-- =============================================================
-- 8. RAG evaluation task and case tables
-- =============================================================
CREATE TABLE IF NOT EXISTS agentx_rag_evaluation (
    id                  BIGSERIAL PRIMARY KEY,
    evaluation_id       VARCHAR(64) NOT NULL,
    user_id             VARCHAR(64) NOT NULL DEFAULT '',
    name                VARCHAR(100) NOT NULL,
    status              VARCHAR(32) NOT NULL DEFAULT 'queued',
    progress            DOUBLE PRECISION NOT NULL DEFAULT 0,
    threshold           DOUBLE PRECISION NOT NULL DEFAULT 0.7,
    rag_endpoint        VARCHAR(1000),
    selected_metrics    JSONB DEFAULT '[]',
    concurrency         INT NOT NULL DEFAULT 1,
    weights             JSONB DEFAULT '{}',
    dataset_snapshot    JSONB NOT NULL DEFAULT '{}',
    model_config        JSONB NOT NULL DEFAULT '{}',
    models              JSONB NOT NULL DEFAULT '{}',
    stages              JSONB NOT NULL DEFAULT '[]',
    metric_definitions  JSONB NOT NULL DEFAULT '{}',
    report_json         JSONB,
    overall_score       DOUBLE PRECISION,
    error_msg           TEXT,
    started_at          TIMESTAMPTZ,
    completed_at        TIMESTAMPTZ,
    resumed_at          TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX uk_rag_eval_id ON agentx_rag_evaluation(evaluation_id);
CREATE INDEX idx_rag_eval_user_created ON agentx_rag_evaluation(user_id, created_at DESC);
CREATE INDEX idx_rag_eval_status ON agentx_rag_evaluation(status);

CREATE TABLE IF NOT EXISTS agentx_rag_evaluation_case (
    id                  BIGSERIAL PRIMARY KEY,
    case_id             VARCHAR(64) NOT NULL,
    evaluation_id       VARCHAR(64) NOT NULL,
    user_id             VARCHAR(64) NOT NULL DEFAULT '',
    sample_index        INT NOT NULL,
    sample_id           VARCHAR(128) NOT NULL,
    status              VARCHAR(32) NOT NULL DEFAULT 'pending',
    progress            DOUBLE PRECISION NOT NULL DEFAULT 0,
    question            TEXT NOT NULL,
    reference           TEXT,
    reference_contexts  JSONB DEFAULT '[]',
    response            TEXT,
    retrieved_contexts  JSONB DEFAULT '[]',
    metrics             JSONB,
    result_json         JSONB,
    error_msg           TEXT,
    difficulty          VARCHAR(32),
    category            VARCHAR(100),
    question_type       VARCHAR(32),
    source_mode         VARCHAR(32),
    started_at          TIMESTAMPTZ,
    completed_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX uk_rag_eval_case_id ON agentx_rag_evaluation_case(case_id);
CREATE INDEX idx_rag_eval_case_eval_status ON agentx_rag_evaluation_case(evaluation_id, status, sample_index);
CREATE INDEX idx_rag_eval_case_eval_index ON agentx_rag_evaluation_case(evaluation_id, sample_index);
CREATE INDEX idx_rag_eval_case_user ON agentx_rag_evaluation_case(user_id);

COMMENT ON TABLE agentx_rag_evaluation IS 'RAG evaluation task table';
COMMENT ON TABLE agentx_rag_evaluation_case IS 'Per-sample RAG evaluation execution table';
