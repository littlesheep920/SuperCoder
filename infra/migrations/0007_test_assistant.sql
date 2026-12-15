-- SuperCoder migration 0007: Stage-4 Integration Testing Report Agent Workbench.
--
-- Adds three tables linked to project_instance:
--   1. project_test_session  : natural-language test data, uploaded logs/CSV, coverage audit, follow-ups, defects
--   2. project_test_document : revisioned integration test acceptance reports & confirmed deliverables (feeds history)
--   3. project_test_message  : context-aware plain-text side chat history with optional markdown patch suggestions

CREATE TABLE IF NOT EXISTS project_test_session (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    raw_test_input MEDIUMTEXT NOT NULL,
    environment_notes MEDIUMTEXT NOT NULL,
    attachments_json JSON NOT NULL,
    selected_resource_ids_json JSON NOT NULL,
    selected_history_doc_ids_json JSON NOT NULL,
    analysis_summary TEXT NOT NULL,
    verdict_recommendation VARCHAR(32) NOT NULL DEFAULT 'pending',
    coverage_items_json JSON NOT NULL,
    defects_json JSON NOT NULL,
    followups_json JSON NOT NULL,
    followup_answers_json JSON NOT NULL,
    last_model_used VARCHAR(128) NULL,
    updated_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_pts_public_id (public_id),
    UNIQUE KEY uq_pts_project (project_id),
    CONSTRAINT fk_pts_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS project_test_document (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    version_no INT UNSIGNED NOT NULL,
    title VARCHAR(240) NOT NULL,
    verdict VARCHAR(32) NOT NULL DEFAULT 'conditional_go',
    status VARCHAR(32) NOT NULL DEFAULT 'draft',
    content_markdown MEDIUMTEXT NOT NULL,
    metrics_summary_json JSON NOT NULL,
    source_summary_json JSON NOT NULL,
    note VARCHAR(1000) NOT NULL DEFAULT '',
    created_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    confirmed_by VARCHAR(160) NULL,
    confirmed_at DATETIME(6) NULL,
    UNIQUE KEY uq_ptd_public_id (public_id),
    UNIQUE KEY uq_ptd_project_version (project_id, version_no),
    KEY idx_ptd_status_confirmed (status, confirmed_at),
    CONSTRAINT fk_ptd_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS project_test_message (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    role VARCHAR(16) NOT NULL,
    content MEDIUMTEXT NOT NULL,
    suggested_markdown MEDIUMTEXT NULL,
    created_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_ptm_public_id (public_id),
    KEY idx_ptm_project_created (project_id, created_at),
    CONSTRAINT fk_ptm_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;
