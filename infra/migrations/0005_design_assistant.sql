-- SuperCoder migration 0005: Stage-2 System Design AI Workbench.
--
-- Adds three tables linked to project_instance:
--   1. project_design_session  : upstream requirement override, technical constraints, architecture options, review findings
--   2. project_design_document : revisioned system design drafts & confirmed deliverables (also feeds design history)
--   3. project_design_message  : context-aware side chat history with optional markdown patch suggestions

CREATE TABLE IF NOT EXISTS project_design_session (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    requirement_override MEDIUMTEXT NOT NULL,
    constraints_input MEDIUMTEXT NOT NULL,
    attachments_json JSON NOT NULL,
    selected_resource_ids_json JSON NOT NULL,
    selected_history_doc_ids_json JSON NOT NULL,
    analysis_summary TEXT NOT NULL,
    decisions_json JSON NOT NULL,
    selected_decisions_json JSON NOT NULL,
    review_summary TEXT NOT NULL,
    coverage_items_json JSON NOT NULL,
    review_findings_json JSON NOT NULL,
    last_model_used VARCHAR(128) NULL,
    updated_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_pds_public_id (public_id),
    UNIQUE KEY uq_pds_project (project_id),
    CONSTRAINT fk_pds_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS project_design_document (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    version_no INT UNSIGNED NOT NULL,
    title VARCHAR(240) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'draft',
    content_markdown MEDIUMTEXT NOT NULL,
    source_summary_json JSON NOT NULL,
    note VARCHAR(1000) NOT NULL DEFAULT '',
    created_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    confirmed_by VARCHAR(160) NULL,
    confirmed_at DATETIME(6) NULL,
    UNIQUE KEY uq_pdd_public_id (public_id),
    UNIQUE KEY uq_pdd_project_version (project_id, version_no),
    INDEX idx_pdd_status_confirmed (status, confirmed_at),
    CONSTRAINT fk_pdd_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS project_design_message (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    role VARCHAR(24) NOT NULL,
    content MEDIUMTEXT NOT NULL,
    suggested_markdown MEDIUMTEXT NULL,
    created_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_pdm_public_id (public_id),
    INDEX idx_pdm_project_created (project_id, created_at),
    CONSTRAINT fk_pdm_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;
