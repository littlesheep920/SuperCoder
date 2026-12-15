-- SuperCoder migration 0006: Stage-3 Development Implementation AI Workbench.
--
-- Adds two tables linked to project_instance:
--   1. project_dev_session : editable progress task table, per-task cached agent briefs, extracted asset candidates
--   2. project_dev_message : context-aware plain-text side chat history

CREATE TABLE IF NOT EXISTS project_dev_session (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    context_override MEDIUMTEXT NOT NULL,
    extra_notes MEDIUMTEXT NOT NULL,
    attachments_json JSON NOT NULL,
    selected_resource_ids_json JSON NOT NULL,
    plan_summary TEXT NOT NULL,
    tasks_json JSON NOT NULL,
    extracted_assets_json JSON NOT NULL,
    last_model_used VARCHAR(128) NULL,
    updated_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_pdev_public_id (public_id),
    UNIQUE KEY uq_pdev_project (project_id),
    CONSTRAINT fk_pdev_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS project_dev_message (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    role VARCHAR(16) NOT NULL,
    content MEDIUMTEXT NOT NULL,
    created_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_pdevm_public_id (public_id),
    KEY idx_pdevm_project_created (project_id, created_at),
    CONSTRAINT fk_pdevm_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;
