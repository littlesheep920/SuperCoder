-- SuperCoder migration 0004: Stage-1 Requirement Analysis AI Workbench.
--
-- Adds three tables linked to project_instance:
--   1. project_requirement_session  : raw input, uploaded files summary, references, diagnosis & clarifications
--   2. project_requirement_document : revisioned requirement drafts & confirmed deliverables (also feeds history)
--   3. project_requirement_message  : context-aware side chat history with optional markdown patch suggestions

CREATE TABLE IF NOT EXISTS project_requirement_session (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    raw_input MEDIUMTEXT NOT NULL,
    attachments_json JSON NOT NULL,
    selected_resource_ids_json JSON NOT NULL,
    selected_history_doc_ids_json JSON NOT NULL,
    diagnosis_summary TEXT NOT NULL,
    checklist_items_json JSON NOT NULL,
    ambiguities_json JSON NOT NULL,
    clarifications_json JSON NOT NULL,
    last_model_used VARCHAR(128) NULL,
    updated_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_prs_public_id (public_id),
    UNIQUE KEY uq_prs_project (project_id),
    CONSTRAINT fk_prs_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS project_requirement_document (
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
    UNIQUE KEY uq_prd_public_id (public_id),
    UNIQUE KEY uq_prd_project_version (project_id, version_no),
    INDEX idx_prd_status_confirmed (status, confirmed_at),
    CONSTRAINT fk_prd_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS project_requirement_message (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    role VARCHAR(24) NOT NULL,
    content MEDIUMTEXT NOT NULL,
    suggested_markdown MEDIUMTEXT NULL,
    created_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_prm_public_id (public_id),
    INDEX idx_prm_project_created (project_id, created_at),
    CONSTRAINT fk_prm_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;
