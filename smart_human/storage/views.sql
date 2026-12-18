-- Analysis views over the node tables. Replace `PROJECT.smart_human` with the dataset (SH_BQ_DATASET).
-- Each node_<stage> table holds what that stage wrote; .jsonl files are one row per line, other files in parts.

-- Every SMS and email after dedupe (N3), one row per message.
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_messages` AS
SELECT batch_id, user_id, SAFE.PARSE_JSON(content) AS msg
FROM `PROJECT.smart_human.node_n3_clean` WHERE path = 'run/n3/messages.jsonl' AND NOT deleted;

-- Labelled messages (N4): template, kind, amount, account per message.
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_labelled_messages` AS
SELECT batch_id, user_id, SAFE.PARSE_JSON(content) AS row
FROM `PROJECT.smart_human.node_n4_label` WHERE path = 'run/n4/labelled_messages.jsonl' AND NOT deleted;

-- Ledger (N5): every money movement, and the categorised ledger (N7).
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_ledger` AS
SELECT batch_id, user_id, SAFE.PARSE_JSON(content) AS row
FROM `PROJECT.smart_human.node_n5_ledger` WHERE path = 'run/n5/ledger.jsonl' AND NOT deleted;

CREATE OR REPLACE VIEW `PROJECT.smart_human.v_ledger_categorised` AS
SELECT batch_id, user_id, SAFE.PARSE_JSON(content) AS row
FROM `PROJECT.smart_human.node_n7_counterparties` WHERE path = 'run/n7/ledger_categorised.jsonl' AND NOT deleted;

-- Statement rows read from bank and card statements (N6).
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_statement_txns` AS
SELECT batch_id, user_id, SAFE.PARSE_JSON(content) AS row
FROM `PROJECT.smart_human.node_n6_statements` WHERE path = 'run/n6/statement_txns.jsonl' AND NOT deleted;

-- Whole-file outputs: loans (N8), profile json and markdown (N9), one row per batch and user.
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_loans` AS
SELECT batch_id, user_id, SAFE.PARSE_JSON(STRING_AGG(content, '' ORDER BY part_no)) AS loans
FROM `PROJECT.smart_human.node_n8_loans` WHERE path = 'run/n8/loans.json' AND NOT deleted GROUP BY batch_id, user_id;

-- The profile service streams these in; a retried attempt adds rows, so take each user's newest write.
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_profile` AS
SELECT j.batch_id, j.user_id, SAFE.PARSE_JSON(j.profile_json) AS profile, m.profile_md, j.built_at
FROM (SELECT batch_id, user_id, created_at AS built_at, STRING_AGG(content, '' ORDER BY part_no) AS profile_json
      FROM `PROJECT.smart_human.node_n9_build_profile` WHERE path = 'run/n9/profile_v1.1.json' AND NOT deleted
      GROUP BY 1, 2, 3 QUALIFY ROW_NUMBER() OVER (PARTITION BY batch_id, user_id ORDER BY built_at DESC) = 1) j
LEFT JOIN (SELECT batch_id, user_id, STRING_AGG(content, '' ORDER BY part_no) AS profile_md
           FROM `PROJECT.smart_human.node_n9_render` WHERE path = 'run/n9/profile_v1.1.md' AND NOT deleted
           GROUP BY batch_id, user_id, created_at QUALIFY ROW_NUMBER() OVER (PARTITION BY batch_id, user_id ORDER BY created_at DESC) = 1) m
USING (batch_id, user_id);

-- Facts handed to the profile service: one row per batch and user (newest manifest first if facts were rebuilt).
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_facts_ready` AS
SELECT batch_id, user_id, as_of, source, contract, manifest_sha, ARRAY_LENGTH(JSON_KEYS(PARSE_JSON(files))) AS files, created_at
FROM `PROJECT.smart_human.facts_ready`
QUALIFY ROW_NUMBER() OVER (PARTITION BY batch_id, user_id ORDER BY created_at DESC) = 1;

-- Batch status: one row per batch, stage and user.
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_batch_status` AS
SELECT batch_id, stage, status, COUNT(*) AS users, ROUND(AVG(secs), 1) AS avg_secs
FROM (SELECT * FROM `PROJECT.smart_human.batch_runs`
      QUALIFY ROW_NUMBER() OVER (PARTITION BY batch_id, user_id, stage ORDER BY created_at DESC) = 1)  -- a rerun's row replaces the earlier one
GROUP BY 1, 2, 3;

-- Library changes by batch and stage: what the learning steps added (live) or dropped.
CREATE OR REPLACE VIEW `PROJECT.smart_human.v_library_changes` AS
SELECT version, file, COUNTIF(NOT deleted) AS lines_live, COUNTIF(deleted) AS lines_dropped, MAX(updated_at) AS changed_at
FROM `PROJECT.smart_human.library_entries` WHERE version != 'seed' GROUP BY 1, 2;
