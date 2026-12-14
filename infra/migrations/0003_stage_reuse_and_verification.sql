-- SuperCoder migration 0003: automated verification gate & stage-based workflow reuse.
--
-- Adds six tables cleanly alongside the frozen Stage 0/1 schema:
--   1. resource_verification_run : real sandbox / LLM-as-a-Judge verification evidence
--   2. workflow_template         : user-defined workflow templates
--   3. workflow_stage            : ordered custom stages inside a workflow template
--   4. project_instance          : concrete project applying a template and progressing by stage
--   5. stage_resource_binding    : proven published resources bound to a template stage
--   6. stage_reuse_event         : cross-project reuse & helpfulness signals

CREATE TABLE IF NOT EXISTS resource_verification_run (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    resource_version_id BIGINT UNSIGNED NOT NULL,
    artifact_hash VARCHAR(80) NOT NULL,
    verifier_mode VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL,
    overall_score SMALLINT UNSIGNED NULL,
    dimension_scores_json JSON NOT NULL,
    case_results_json JSON NOT NULL,
    model_used VARCHAR(128) NULL,
    summary TEXT NOT NULL,
    triggered_by VARCHAR(160) NOT NULL,
    started_at DATETIME(6) NOT NULL,
    finished_at DATETIME(6) NULL,
    UNIQUE KEY uq_rvr_public_id (public_id),
    INDEX idx_rvr_version_hash (resource_version_id, artifact_hash, finished_at),
    INDEX idx_rvr_status (status, finished_at),
    CONSTRAINT fk_rvr_version
        FOREIGN KEY (resource_version_id) REFERENCES resource_version(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS workflow_template (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    slug VARCHAR(160) NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT NOT NULL,
    category VARCHAR(64) NOT NULL DEFAULT 'engineering',
    is_public BOOLEAN NOT NULL DEFAULT TRUE,
    created_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_wt_public_id (public_id),
    UNIQUE KEY uq_wt_slug (slug),
    INDEX idx_wt_creator (created_by, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS workflow_stage (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    template_id BIGINT UNSIGNED NOT NULL,
    stage_key VARCHAR(100) NOT NULL,
    title VARCHAR(200) NOT NULL,
    description TEXT NOT NULL,
    ordinal SMALLINT UNSIGNED NOT NULL,
    UNIQUE KEY uq_ws_public_id (public_id),
    UNIQUE KEY uq_ws_template_key (template_id, stage_key),
    INDEX idx_ws_template_order (template_id, ordinal),
    CONSTRAINT fk_ws_template
        FOREIGN KEY (template_id) REFERENCES workflow_template(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS project_instance (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    template_id BIGINT UNSIGNED NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT NOT NULL,
    current_stage_id BIGINT UNSIGNED NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    created_by VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_pi_public_id (public_id),
    INDEX idx_pi_template (template_id, updated_at),
    INDEX idx_pi_creator (created_by, updated_at),
    CONSTRAINT fk_pi_template
        FOREIGN KEY (template_id) REFERENCES workflow_template(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_pi_stage
        FOREIGN KEY (current_stage_id) REFERENCES workflow_stage(id)
        ON DELETE SET NULL ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS stage_resource_binding (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    template_id BIGINT UNSIGNED NOT NULL,
    stage_id BIGINT UNSIGNED NOT NULL,
    resource_id BIGINT UNSIGNED NOT NULL,
    resource_version_id BIGINT UNSIGNED NOT NULL,
    source_project_id BIGINT UNSIGNED NULL,
    note VARCHAR(1000) NOT NULL DEFAULT '',
    bound_by VARCHAR(160) NOT NULL,
    bound_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_srb_public_id (public_id),
    UNIQUE KEY uq_srb_stage_resource (stage_id, resource_id),
    INDEX idx_srb_resource (resource_id),
    INDEX idx_srb_template (template_id, stage_id),
    CONSTRAINT fk_srb_template
        FOREIGN KEY (template_id) REFERENCES workflow_template(id)
        ON DELETE CASCADE ON UPDATE RESTRICT,
    CONSTRAINT fk_srb_stage
        FOREIGN KEY (stage_id) REFERENCES workflow_stage(id)
        ON DELETE CASCADE ON UPDATE RESTRICT,
    CONSTRAINT fk_srb_resource
        FOREIGN KEY (resource_id) REFERENCES resource(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_srb_version
        FOREIGN KEY (resource_version_id) REFERENCES resource_version(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_srb_project
        FOREIGN KEY (source_project_id) REFERENCES project_instance(id)
        ON DELETE SET NULL ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;

CREATE TABLE IF NOT EXISTS stage_reuse_event (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    public_id CHAR(26) NOT NULL,
    project_id BIGINT UNSIGNED NOT NULL,
    stage_id BIGINT UNSIGNED NOT NULL,
    resource_id BIGINT UNSIGNED NOT NULL,
    resource_version_id BIGINT UNSIGNED NOT NULL,
    actor_id VARCHAR(160) NOT NULL,
    feedback VARCHAR(32) NOT NULL DEFAULT 'adopted',
    comment VARCHAR(1000) NOT NULL DEFAULT '',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_sre_public_id (public_id),
    INDEX idx_sre_resource (resource_id, created_at),
    INDEX idx_sre_project_stage (project_id, stage_id),
    CONSTRAINT fk_sre_project
        FOREIGN KEY (project_id) REFERENCES project_instance(id)
        ON DELETE CASCADE ON UPDATE RESTRICT,
    CONSTRAINT fk_sre_stage
        FOREIGN KEY (stage_id) REFERENCES workflow_stage(id)
        ON DELETE CASCADE ON UPDATE RESTRICT,
    CONSTRAINT fk_sre_resource
        FOREIGN KEY (resource_id) REFERENCES resource(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_sre_version
        FOREIGN KEY (resource_version_id) REFERENCES resource_version(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_cs;
