-- Synthetic Hermes Agent state.db fixture (tests/fixtures/hermes). Column names follow the public
-- schema (NousResearch/hermes-agent, persistence/sqlite/_schema_ddl.py). Every value is invented.
-- Profile `default`: current schema, every scenario.

CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    runtime_revision INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    created_source TEXT,
    user_id TEXT,
    model TEXT,
    model_config TEXT,
    parent_session_id TEXT,
    started_at REAL NOT NULL,
    ended_at REAL,
    end_reason TEXT,
    message_count INTEGER DEFAULT 0,
    tool_call_count INTEGER DEFAULT 0,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0,
    cache_write_tokens INTEGER DEFAULT 0,
    cwd TEXT,
    git_branch TEXT,
    git_repo_root TEXT,
    estimated_cost_usd REAL,
    actual_cost_usd REAL,
    title TEXT,
    rewind_count INTEGER NOT NULL DEFAULT 0,
    tool_names TEXT
);

CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL,
    content TEXT,
    tool_call_id TEXT,
    tool_calls TEXT,
    tool_name TEXT,
    timestamp REAL NOT NULL,
    token_count INTEGER,
    finish_reason TEXT,
    display_metadata TEXT,
    _compressed_summary INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    compacted INTEGER NOT NULL DEFAULT 0,
    message_uid TEXT,
    display_kind TEXT
);

INSERT INTO sessions (id, source, started_at, ended_at, created_source, end_reason, cwd, git_repo_root, git_branch, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, estimated_cost_usd, actual_cost_usd, rewind_count) VALUES ('h-cli-1', 'cli', 1795165200, 1795166400, 'cli', 'cli_close', '/home/user/src/app', '/home/user/src/app', 'feat/login', 1200, 340, 5000, 200, 0.04, 0.05, 0);
INSERT INTO sessions (id, source, started_at, ended_at, created_source, parent_session_id, model_config, cwd, git_repo_root, input_tokens, output_tokens, estimated_cost_usd) VALUES ('h-sub-1', 'subagent', 1795165220, 1795165250, 'subagent', 'h-cli-1', '{"_delegate_from": "h-cli-1"}', '/home/user/src/app', '/home/user/src/app', 50, 20, 0.002);
INSERT INTO sessions (id, source, started_at, ended_at, created_source, parent_session_id, end_reason, cwd, git_repo_root) VALUES ('h-cli-2', 'cli', 1795168200, 1795168300, 'cli', 'h-cli-1', 'user_exit', '/home/user/src/app', '/home/user/src/app');
INSERT INTO sessions (id, source, started_at, ended_at, parent_session_id) VALUES ('h-odd-1', 'mystery', 1795165240, 1795165260, 'h-cli-1');
INSERT INTO sessions (id, source, started_at, ended_at, created_source, rewind_count, cwd, git_branch, input_tokens, output_tokens) VALUES ('h-compact-1', 'cli', 1795170200, 1795170800, 'cli', 1, '/home/user/src/parser', 'main', 900, 300);
INSERT INTO sessions (id, source, started_at, ended_at, created_source, end_reason, cwd, git_branch, input_tokens, output_tokens, estimated_cost_usd) VALUES ('h-rot-1', 'local', 1795172200, 1795172500, 'tui', 'compression', '/home/user/src/tool', 'port', 100, 50, 0.01);
INSERT INTO sessions (id, source, started_at, ended_at, created_source, parent_session_id, end_reason, cwd, git_branch, input_tokens, output_tokens, estimated_cost_usd) VALUES ('h-rot-2', 'local', 1795172500, 1795172800, 'tui', 'h-rot-1', 'tui_close', '/home/user/src/tool', 'port', 200, 80, 0.02);
INSERT INTO sessions (id, source, started_at, ended_at, created_source, parent_session_id) VALUES ('h-rot-sub', 'subagent', 1795172520, 1795172540, 'subagent', 'h-rot-2');
INSERT INTO sessions (id, source, started_at, ended_at, end_reason) VALUES ('h-cron-1', 'cron', 1795174200, 1795174300, 'done');
INSERT INTO sessions (id, source, started_at, ended_at, end_reason, message_count, tool_call_count) VALUES ('h-cron-empty-1', 'cron', 1795174400, 1795174401, 'startup_orphan_reap', 0, 0);
INSERT INTO sessions (id, source, started_at, ended_at, end_reason, message_count, tool_call_count) VALUES ('h-cron-empty-2', 'cron', 1795174500, 1795174500, 'cron_suppressed', 0, 0);
INSERT INTO sessions (id, source, started_at, ended_at, user_id) VALUES ('h-tg-1', 'telegram', 1795174700, 1795174760, 'platform-user-1');
INSERT INTO sessions (id, source, started_at, ended_at) VALUES ('h-local-1', 'local', 1795174800, 1795174820);
INSERT INTO sessions (id, source, started_at, ended_at, created_source, end_reason) VALUES ('h-desk-1', 'desktop', 1795176000, 1795176600, 'desktop', 'desktop_close');
INSERT INTO sessions (id, source, started_at, ended_at, created_source, end_reason) VALUES ('h-orch-1', 'desktop', 1795177000, 1795177300, 'desktop', 'desktop_close');
INSERT INTO sessions (id, source, started_at, ended_at, created_source) VALUES ('h-old-1', 'cli', 1793165200, 1793166200, 'cli');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (1, 'h-cli-1', 'user', 'Add a login form. Context: https://github.com/example-org/example-repo/pull/12', 1795165201, 'c1-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (2, 'h-cli-1', 'assistant', NULL, 1795165205, 'c1-a1', '[{"id": "call_cl1", "type": "function", "function": {"name": "clarify", "arguments": "{\"questions\": [{\"question\": \"Which framework?\", \"choices\": [\"React\", \"Vue\"]}]}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (3, 'h-cli-1', 'tool', '{"responses": [{"question": "Which framework?", "choices_offered": ["React", "Vue"], "status": "answered", "user_response": "React"}], "outcome": "answered"}', 1795165260, 'c1-t1', 'call_cl1', 'clarify');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (4, 'h-cli-1', 'assistant', NULL, 1795165265, 'c1-a2', '[{"id": "call_t1", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"rm -rf build\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (5, 'h-cli-1', 'tool', '{"output": "", "exit_code": 0, "error": null, "approval": "Command required approval (recursive delete) and was approved by the user."}', 1795165267, 'c1-t2', 'call_t1', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (6, 'h-cli-1', 'assistant', NULL, 1795165270, 'c1-a3', '[{"id": "call_t2", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"git push --force\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (7, 'h-cli-1', 'tool', '{"error": "BLOCKED: User denied this command. The user has NOT consented to this action. Do NOT retry this command.", "status": "blocked"}', 1795165272, 'c1-t3', 'call_t2', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (8, 'h-cli-1', 'assistant', NULL, 1795165275, 'c1-a4', '[{"id": "call_t3", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"chmod -R 777 /\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (9, 'h-cli-1', 'tool', '{"error": "BLOCKED: Command timed out without user response. Silence is not consent.", "status": "blocked"}', 1795165877, 'c1-t4', 'call_t3', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (10, 'h-cli-1', 'assistant', NULL, 1795165880, 'c1-a5', '[{"id": "call_cl2", "type": "function", "function": {"name": "clarify", "arguments": "{\"questions\": [{\"question\": \"Which port?\", \"choices\": [\"80\", \"8080\"]}]}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (11, 'h-cli-1', 'tool', '{"responses": [{"question": "Which port?", "choices_offered": ["80", "8080"], "status": "skipped"}], "outcome": "skipped"}', 1795165900, 'c1-t5', 'call_cl2', 'clarify');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (12, 'h-cli-1', 'assistant', NULL, 1795165905, 'c1-a6', '[{"id": "call_t4", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"sleep 600\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (13, 'h-cli-1', 'tool', '{"output": "waiting\n[Command interrupted]", "exit_code": 130, "error": null}', 1795165920, 'c1-t6', 'call_t4', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (14, 'h-cli-1', 'assistant', 'The command was interrupted. Should I also add a password reset link?', 1795165925, 'c1-a7');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (15, 'h-cli-1', 'user', 'Yes, add it.', 1795166000, 'c1-u2');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (16, 'h-cli-1', 'assistant', NULL, 1795166005, 'c1-a8', '[{"id": "call_t5", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"gh pr comment 12 --repo example-org/example-repo --body ''login form added''\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (17, 'h-cli-1', 'tool', '{"output": "https://github.com/example-org/example-repo/pull/12#issuecomment-555001\n", "exit_code": 0}', 1795166008, 'c1-t7', 'call_t5', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (18, 'h-cli-1', 'assistant', NULL, 1795166010, 'c1-a9', '[{"id": "call_t6", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"git commit -m login\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (19, 'h-cli-1', 'tool', '{"output": "[feat/login 1a2b3c4] add login form\n 2 files changed", "exit_code": 0}', 1795166012, 'c1-t8', 'call_t6', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (20, 'h-cli-1', 'assistant', 'Done. The login form and the reset link are added.', 1795166015, 'c1-a10');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (21, 'h-cli-1', 'user', 'Thanks, now update the readme', 1795166200, 'c1-u3');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (22, 'h-cli-1', 'assistant', 'README updated.', 1795166210, 'c1-a11');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (23, 'h-sub-1', 'user', 'Investigate the failing build step', 1795165220, 's1-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (24, 'h-sub-1', 'assistant', NULL, 1795165225, 's1-a1', '[{"id": "call_d1", "type": "function", "function": {"name": "tool_call", "arguments": "{\"calls\": [{\"name\": \"terminal\", \"arguments\": {\"command\": \"rm -rf tmp\"}}]}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (25, 'h-sub-1', 'tool', '{"output": "", "exit_code": 0, "error": null, "approval": "Command required approval (recursive delete) and was approved by the user."}', 1795165227, 's1-t1', 'call_d1', 'tool_call');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (26, 'h-sub-1', 'assistant', NULL, 1795165230, 's1-a2', '[{"id": "call_d2", "type": "function", "function": {"name": "read_file", "arguments": "{\"path\": \"build.log\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (27, 'h-sub-1', 'tool', 'the step fails on a missing env var', 1795165231, 's1-t2', 'call_d2', 'read_file');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (28, 'h-sub-1', 'assistant', 'The step fails because of a missing env var.', 1795165245, 's1-a3');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (29, 'h-cli-2', 'user', 'Continue the README work', 1795168201, 'k2-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (30, 'h-cli-2', 'assistant', 'Continuing.', 1795168250, 'k2-a1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (31, 'h-odd-1', 'user', 'x', 1795165241, 'o1-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (32, 'h-compact-1', 'user', 'Refactor the parser', 1795170201, 'p-u1', 0, 1);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (33, 'h-compact-1', 'assistant', 'Which module should I start with?', 1795170210, 'p-a1', 0, 1);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (34, 'h-compact-1', 'user', 'The tokenizer.', 1795170220, 'p-u2', 0, 1);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted, tool_calls) VALUES (35, 'h-compact-1', 'assistant', NULL, 1795170230, 'p-a2', 0, 1, '[{"id": "call_k1", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"ls\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, active, compacted) VALUES (36, 'h-compact-1', 'tool', '{"output": "tokenizer.py", "exit_code": 0}', 1795170231, 'p-t1', 'call_k1', 'terminal', 0, 1);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted, _compressed_summary) VALUES (37, 'h-compact-1', 'user', '[summary of earlier turns]', 1795170300, 'p-s1', 1, 0, 1);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (38, 'h-compact-1', 'user', 'Refactor the parser', 1795170201, 'p-u1', 1, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (39, 'h-compact-1', 'assistant', 'Which module should I start with?', 1795170210, 'p-a1', 1, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (40, 'h-compact-1', 'user', 'The tokenizer.', 1795170220, 'p-u2', 1, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted, tool_calls) VALUES (41, 'h-compact-1', 'assistant', NULL, 1795170230, 'p-a2', 1, 0, '[{"id": "call_k1", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"ls\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, active, compacted) VALUES (42, 'h-compact-1', 'tool', '{"output": "tokenizer.py", "exit_code": 0}', 1795170231, 'p-t1', 'call_k1', 'terminal', 1, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (43, 'h-compact-1', 'assistant', 'Parser refactored.', 1795170400, 'p-a3', 1, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (44, 'h-compact-1', 'user', 'Also rename the tokenizer', 1795170500, 'p-r1', 0, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (45, 'h-compact-1', 'assistant', 'Renamed.', 1795170510, 'p-r2', 0, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (46, 'h-compact-1', 'user', 'Actually skip the rename, run the tests', 1795170600, 'p-u3', 1, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, active, compacted) VALUES (47, 'h-compact-1', 'assistant', 'Tests pass.', 1795170700, 'p-a4', 1, 0);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (48, 'h-rot-1', 'user', 'Port the CLI to the new API', 1795172201, 'r-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (49, 'h-rot-1', 'assistant', NULL, 1795172210, 'r-a1', '[{"id": "call_r1", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"git status\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (50, 'h-rot-1', 'tool', '{"output": "clean", "exit_code": 0}', 1795172211, 'r-t1', 'call_r1', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (51, 'h-rot-1', 'assistant', 'Ported the argument parser. Want me to continue with the config loader?', 1795172300, 'r-a2');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, _compressed_summary) VALUES (52, 'h-rot-2', 'user', '[summary of earlier turns]', 1795172500, 'r-s1', 1);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (53, 'h-rot-2', 'user', 'Port the CLI to the new API', 1795172201, 'r-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (54, 'h-rot-2', 'assistant', 'Ported the argument parser. Want me to continue with the config loader?', 1795172300, 'r-a2');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (55, 'h-rot-2', 'user', 'Yes, continue.', 1795172510, 'r-u2');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (56, 'h-rot-2', 'assistant', 'Config loader ported.', 1795172700, 'r-a3');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (57, 'h-rot-sub', 'user', 'Check the lint rules', 1795172521, 'rs-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (58, 'h-rot-sub', 'assistant', 'Lint rules checked.', 1795172530, 'rs-a1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (59, 'h-cron-1', 'user', 'Run the nightly report', 1795174201, 'cr-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (60, 'h-cron-1', 'assistant', 'Report generated.', 1795174250, 'cr-a1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (61, 'h-tg-1', 'user', 'hello', 1795174701, 'tg-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (62, 'h-tg-1', 'assistant', 'Hi.', 1795174710, 'tg-a1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (63, 'h-local-1', 'user', 'hello', 1795174801, 'lo-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (64, 'h-local-1', 'assistant', 'Hi.', 1795174810, 'lo-a1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (65, 'h-old-1', 'user', 'an old task', 1793165700, 'old-u1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (66, 'h-desk-1', 'user', 'Draft the release notes.', 1795176001, 'dk-66', NULL);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (67, 'h-desk-1', 'assistant', 'Working on it.', 1795176010, 'dk-67', NULL);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (68, 'h-desk-1', 'user', '[synthetic hidden context]', 1795176020, 'dk-68', 'hidden');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (69, 'h-desk-1', 'assistant', 'Should I include the changelog?', 1795176030, 'dk-69', NULL);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (70, 'h-desk-1', 'user', '[synthetic internal notification]', 1795176040, 'dk-70', 'internal_notification');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (71, 'h-desk-1', 'user', '[synthetic process complete]', 1795176050, 'dk-71', 'process_complete');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (72, 'h-desk-1', 'user', '[synthetic delegation complete]', 1795176060, 'dk-72', 'async_delegation_complete');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (73, 'h-desk-1', 'user', '[CONTEXT COMPACTION] synthetic summary of earlier turns', 1795176070, 'dk-73', NULL);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (74, 'h-desk-1', 'user', 'Yes, include it.', 1795176080, 'dk-74', NULL);
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls) VALUES (75, 'h-desk-1', 'assistant', NULL, 1795176090, 'dk-75', '[{"id": "call_d1", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"ls\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, display_kind) VALUES (76, 'h-desk-1', 'user', 'Use the short format.', 1795176095, 'dk-76', 'steer');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name) VALUES (77, 'h-desk-1', 'tool', '{"output": "notes.md", "exit_code": 0}', 1795176100, 'dk-77', 'call_d1', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (78, 'h-desk-1', 'assistant', 'Done.', 1795176110, 'dk-78');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (79, 'h-orch-1', 'user', '  ORCH-TEST: synthetic brief for the build task.', 1795177001, 'or-79');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (80, 'h-orch-1', 'assistant', 'Started.', 1795177010, 'or-80');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (81, 'h-orch-1', 'user', 'ORCH-TEST: synthetic relay of the next step.', 1795177020, 'or-81');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (82, 'h-orch-1', 'assistant', 'Next step done.', 1795177030, 'or-82');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (83, 'h-orch-1', 'user', 'Thanks, also run the linter.', 1795177040, 'or-83');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid) VALUES (84, 'h-orch-1', 'assistant', 'Linted.', 1795177050, 'or-84');
