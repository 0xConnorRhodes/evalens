-- Run configuration and external tool telemetry.
ALTER TABLE research_run ADD COLUMN runner TEXT;
ALTER TABLE research_run ADD COLUMN search_provider TEXT;
ALTER TABLE research_run ADD COLUMN fetch_provider TEXT;
ALTER TABLE research_run ADD COLUMN provider_options TEXT;
ALTER TABLE research_run ADD COLUMN tool_names TEXT;
ALTER TABLE research_run ADD COLUMN procedure_prompt_hash TEXT;
ALTER TABLE research_run ADD COLUMN procedure_prompt_source TEXT;
ALTER TABLE research_run ADD COLUMN manufacturer_prompt_mode TEXT;
ALTER TABLE research_run ADD COLUMN evalens_version TEXT;
ALTER TABLE research_run_item ADD COLUMN external_tool_counts TEXT;
ALTER TABLE research_run_item ADD COLUMN external_cost_usd REAL CHECK (external_cost_usd >= 0);
ALTER TABLE research_run_item ADD COLUMN prompt_hash TEXT;
ALTER TABLE research_run_item ADD COLUMN input_tokens INTEGER CHECK (input_tokens >= 0);
ALTER TABLE research_run_item ADD COLUMN output_tokens INTEGER CHECK (output_tokens >= 0);
