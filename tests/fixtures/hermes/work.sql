-- Synthetic Hermes Agent state.db fixture (tests/fixtures/hermes). Column names follow the public
-- schema (NousResearch/hermes-agent, persistence/sqlite/_schema_ddl.py). Every value is invented.
-- Profile `work`: columns in a different order, with extra unused columns.

CREATE TABLE sessions (
    tool_names TEXT,
    rewind_count INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    actual_cost_usd REAL,
    estimated_cost_usd REAL,
    git_repo_root TEXT,
    git_branch TEXT,
    cwd TEXT,
    cache_write_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    input_tokens INTEGER DEFAULT 0,
    tool_call_count INTEGER DEFAULT 0,
    message_count INTEGER DEFAULT 0,
    end_reason TEXT,
    ended_at REAL,
    started_at REAL NOT NULL,
    parent_session_id TEXT,
    model_config TEXT,
    model TEXT,
    user_id TEXT,
    created_source TEXT,
    source TEXT NOT NULL,
    runtime_revision INTEGER NOT NULL DEFAULT 0,
    id TEXT PRIMARY KEY,
    billing_provider TEXT,
    profile_name TEXT
);

CREATE TABLE messages (
    message_uid TEXT,
    compacted INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    _compressed_summary INTEGER NOT NULL DEFAULT 0,
    display_metadata TEXT,
    finish_reason TEXT,
    token_count INTEGER,
    timestamp REAL NOT NULL,
    tool_name TEXT,
    tool_calls TEXT,
    tool_call_id TEXT,
    content TEXT,
    role TEXT NOT NULL,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reasoning TEXT,
    platform_message_id TEXT
);

INSERT INTO sessions (id, source, started_at, ended_at, created_source, end_reason, cwd, git_repo_root, git_branch, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, estimated_cost_usd, actual_cost_usd, rewind_count, billing_provider, profile_name) VALUES ('h-cli-1', 'cli', 1795165200, 1795166400, 'cli', 'cli_close', '/home/user/src/app', '/home/user/src/app', 'feat/login', 1200, 340, 5000, 200, 0.04, 0.05, 0, 'example-provider', 'work');
INSERT INTO sessions (id, source, started_at, ended_at, created_source, parent_session_id, model_config, cwd, git_repo_root, input_tokens, output_tokens, estimated_cost_usd, billing_provider, profile_name) VALUES ('h-sub-1', 'subagent', 1795165220, 1795165250, 'subagent', 'h-cli-1', '{"_delegate_from": "h-cli-1"}', '/home/user/src/app', '/home/user/src/app', 50, 20, 0.002, 'example-provider', 'work');
INSERT INTO sessions (id, source, started_at, ended_at, created_source, end_reason, cwd, git_branch, input_tokens, output_tokens, estimated_cost_usd, billing_provider, profile_name) VALUES ('h-rot-1', 'local', 1795172200, 1795172500, 'tui', 'compression', '/home/user/src/tool', 'port', 100, 50, 0.01, 'example-provider', 'work');
INSERT INTO sessions (id, source, started_at, ended_at, created_source, parent_session_id, end_reason, cwd, git_branch, input_tokens, output_tokens, estimated_cost_usd, billing_provider, profile_name) VALUES ('h-rot-2', 'local', 1795172500, 1795172800, 'tui', 'h-rot-1', 'tui_close', '/home/user/src/tool', 'port', 200, 80, 0.02, 'example-provider', 'work');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (1, 'h-cli-1', 'user', 'Add a login form. Context: https://github.com/example-org/example-repo/pull/12', 1795165201, 'c1-u1', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (2, 'h-cli-1', 'assistant', NULL, 1795165205, 'c1-a1', '[{"id": "call_cl1", "type": "function", "function": {"name": "clarify", "arguments": "{\"questions\": [{\"question\": \"Which framework?\", \"choices\": [\"React\", \"Vue\"]}]}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (3, 'h-cli-1', 'tool', '{"responses": [{"question": "Which framework?", "choices_offered": ["React", "Vue"], "status": "answered", "user_response": "React"}], "outcome": "answered"}', 1795165260, 'c1-t1', 'call_cl1', 'clarify', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (4, 'h-cli-1', 'assistant', NULL, 1795165265, 'c1-a2', '[{"id": "call_t1", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"rm -rf build\"}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (5, 'h-cli-1', 'tool', '{"output": "", "exit_code": 0, "error": null, "approval": "Command required approval (recursive delete) and was approved by the user."}', 1795165267, 'c1-t2', 'call_t1', 'terminal', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (6, 'h-cli-1', 'assistant', NULL, 1795165270, 'c1-a3', '[{"id": "call_t2", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"git push --force\"}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (7, 'h-cli-1', 'tool', '{"error": "BLOCKED: User denied this command. The user has NOT consented to this action. Do NOT retry this command.", "status": "blocked"}', 1795165272, 'c1-t3', 'call_t2', 'terminal', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (8, 'h-cli-1', 'assistant', NULL, 1795165275, 'c1-a4', '[{"id": "call_t3", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"chmod -R 777 /\"}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (9, 'h-cli-1', 'tool', '{"error": "BLOCKED: Command timed out without user response. Silence is not consent.", "status": "blocked"}', 1795165877, 'c1-t4', 'call_t3', 'terminal', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (10, 'h-cli-1', 'assistant', NULL, 1795165880, 'c1-a5', '[{"id": "call_cl2", "type": "function", "function": {"name": "clarify", "arguments": "{\"questions\": [{\"question\": \"Which port?\", \"choices\": [\"80\", \"8080\"]}]}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (11, 'h-cli-1', 'tool', '{"responses": [{"question": "Which port?", "choices_offered": ["80", "8080"], "status": "skipped"}], "outcome": "skipped"}', 1795165900, 'c1-t5', 'call_cl2', 'clarify', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (12, 'h-cli-1', 'assistant', NULL, 1795165905, 'c1-a6', '[{"id": "call_t4", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"sleep 600\"}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (13, 'h-cli-1', 'tool', '{"output": "waiting\n[Command interrupted]", "exit_code": 130, "error": null}', 1795165920, 'c1-t6', 'call_t4', 'terminal', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (14, 'h-cli-1', 'assistant', 'The command was interrupted. Should I also add a password reset link?', 1795165925, 'c1-a7', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (15, 'h-cli-1', 'user', 'Yes, add it.', 1795166000, 'c1-u2', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (16, 'h-cli-1', 'assistant', NULL, 1795166005, 'c1-a8', '[{"id": "call_t5", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"gh pr comment 12 --repo example-org/example-repo --body ''login form added''\"}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (17, 'h-cli-1', 'tool', '{"output": "https://github.com/example-org/example-repo/pull/12#issuecomment-555001\n", "exit_code": 0}', 1795166008, 'c1-t7', 'call_t5', 'terminal', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (18, 'h-cli-1', 'assistant', NULL, 1795166010, 'c1-a9', '[{"id": "call_t6", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"git commit -m login\"}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (19, 'h-cli-1', 'tool', '{"output": "[feat/login 1a2b3c4] add login form\n 2 files changed", "exit_code": 0}', 1795166012, 'c1-t8', 'call_t6', 'terminal', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (20, 'h-cli-1', 'assistant', 'Done. The login form and the reset link are added.', 1795166015, 'c1-a10', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (21, 'h-cli-1', 'user', 'Thanks, now update the readme', 1795166200, 'c1-u3', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (22, 'h-cli-1', 'assistant', 'README updated.', 1795166210, 'c1-a11', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (23, 'h-sub-1', 'user', 'Investigate the failing build step', 1795165220, 's1-u1', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (24, 'h-sub-1', 'assistant', NULL, 1795165225, 's1-a1', '[{"id": "call_d1", "type": "function", "function": {"name": "tool_call", "arguments": "{\"calls\": [{\"name\": \"terminal\", \"arguments\": {\"command\": \"rm -rf tmp\"}}]}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (25, 'h-sub-1', 'tool', '{"output": "", "exit_code": 0, "error": null, "approval": "Command required approval (recursive delete) and was approved by the user."}', 1795165227, 's1-t1', 'call_d1', 'tool_call', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (26, 'h-sub-1', 'assistant', NULL, 1795165230, 's1-a2', '[{"id": "call_d2", "type": "function", "function": {"name": "read_file", "arguments": "{\"path\": \"build.log\"}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (27, 'h-sub-1', 'tool', 'the step fails on a missing env var', 1795165231, 's1-t2', 'call_d2', 'read_file', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (28, 'h-sub-1', 'assistant', 'The step fails because of a missing env var.', 1795165245, 's1-a3', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (48, 'h-rot-1', 'user', 'Port the CLI to the new API', 1795172201, 'r-u1', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_calls, reasoning, platform_message_id) VALUES (49, 'h-rot-1', 'assistant', NULL, 1795172210, 'r-a1', '[{"id": "call_r1", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"git status\"}"}}]', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, tool_call_id, tool_name, reasoning, platform_message_id) VALUES (50, 'h-rot-1', 'tool', '{"output": "clean", "exit_code": 0}', 1795172211, 'r-t1', 'call_r1', 'terminal', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (51, 'h-rot-1', 'assistant', 'Ported the argument parser. Want me to continue with the config loader?', 1795172300, 'r-a2', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, _compressed_summary, reasoning, platform_message_id) VALUES (52, 'h-rot-2', 'user', '[summary of earlier turns]', 1795172500, 'r-s1', 1, 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (53, 'h-rot-2', 'user', 'Port the CLI to the new API', 1795172201, 'r-u1', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (54, 'h-rot-2', 'assistant', 'Ported the argument parser. Want me to continue with the config loader?', 1795172300, 'r-a2', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (55, 'h-rot-2', 'user', 'Yes, continue.', 1795172510, 'r-u2', 'invented', 'pm-1');
INSERT INTO messages (id, session_id, role, content, timestamp, message_uid, reasoning, platform_message_id) VALUES (56, 'h-rot-2', 'assistant', 'Config loader ported.', 1795172700, 'r-a3', 'invented', 'pm-1');
