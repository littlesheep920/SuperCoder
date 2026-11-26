-- SuperCoder generated test reports
-- Migration: 0003_generated_reports
-- Target: MySQL 8.0.16+
--
-- Stores each generated report so that "which model, from which input, produced this
-- document" is answerable later. Without this table a report is a transient string: it exists
-- in the browser for a moment and cannot be checked afterwards, which would make the feature a
-- chat box rather than part of a governed process.
--
-- Forward only: no DROP statements.

SET NAMES utf8mb4 COLLATE utf8mb4_0900_as_cs;

CREATE TABLE generated_report (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    public_id CHAR(26) NOT NULL,
    requested_by VARCHAR(160) NOT NULL,

    -- What went in. The raw text is kept because a report cannot be re-read without it, and the
    -- hash is kept because it is what a reader can verify against a copy they hold.
    source_kind VARCHAR(32) NOT NULL,
    source_text MEDIUMTEXT NOT NULL,
    source_hash VARCHAR(80) NOT NULL,

    -- What came out.
    title VARCHAR(300) NOT NULL,
    report_markdown MEDIUMTEXT NOT NULL,
    report_hash VARCHAR(80) NOT NULL,

    -- Which model produced it, and with what settings. A report whose author cannot be named is
    -- not evidence of anything.
    llm_provider VARCHAR(64) NOT NULL,
    model_id VARCHAR(120) NOT NULL,
    prompt_version VARCHAR(64) NOT NULL,
    temperature DECIMAL(4, 2) NOT NULL DEFAULT 0.00,

    -- Cost and timing, so a reader can judge whether re-running it is cheap.
    prompt_tokens INT UNSIGNED NULL,
    completion_tokens INT UNSIGNED NULL,
    duration_ms BIGINT UNSIGNED NULL,

    created_at DATETIME(6) NOT NULL,

    PRIMARY KEY (id),
    UNIQUE KEY uq_generated_report_public_id (public_id),
    KEY idx_generated_report_created (created_at, id),
    KEY idx_generated_report_requester (requested_by, created_at),
    KEY idx_generated_report_source_hash (source_hash),
    CONSTRAINT ck_generated_report_public_id CHECK (public_id REGEXP '^[0-9A-HJKMNP-TV-Z]{26}$'),
    CONSTRAINT ck_generated_report_source_kind CHECK (source_kind IN ('freeform', 'structured', 'upstream_agent')),
    CONSTRAINT ck_generated_report_hash CHECK (source_hash LIKE 'sha256:%' AND report_hash LIKE 'sha256:%')
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_0900_as_cs;
