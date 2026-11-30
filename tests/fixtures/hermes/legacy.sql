-- Synthetic Hermes Agent state.db fixture (tests/fixtures/hermes). Column names follow the public
-- schema (NousResearch/hermes-agent, persistence/sqlite/_schema_ddl.py). Every value is invented.
-- Profile `legacy`: an older schema without rewind_count, message_uid,
-- created_source or git_repo_root.

CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    parent_session_id TEXT,
    started_at REAL NOT NULL,
    ended_at REAL,
    end_reason TEXT,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    estimated_cost_usd REAL,
    cwd TEXT,
    git_branch TEXT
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
    active INTEGER NOT NULL DEFAULT 1,
    compacted INTEGER NOT NULL DEFAULT 0
);

INSERT INTO sessions (id, source, started_at, ended_at, end_reason, cwd, git_branch, input_tokens, output_tokens, estimated_cost_usd) VALUES ('l-cli-1', 'cli', 1795165200, 1795165500, 'cli_close', '/home/user/src/legacy', 'main', 40, 10, 0.001);
INSERT INTO messages (id, session_id, role, content, timestamp) VALUES (1, 'l-cli-1', 'user', 'List the files in the project', 1795165201);
INSERT INTO messages (id, session_id, role, content, timestamp, tool_calls) VALUES (2, 'l-cli-1', 'assistant', NULL, 1795165205, '[{"id": "call_l1", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"ls\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, tool_call_id, tool_name) VALUES (3, 'l-cli-1', 'tool', '{"output": "a.txt", "exit_code": 0}', 1795165206, 'call_l1', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp, tool_calls) VALUES (4, 'l-cli-1', 'assistant', NULL, 1795165208, '[{"id": "call_l2", "type": "function", "function": {"name": "terminal", "arguments": "{\"command\": \"rm a.txt\"}"}}]');
INSERT INTO messages (id, session_id, role, content, timestamp, tool_call_id, tool_name) VALUES (5, 'l-cli-1', 'tool', '{"output": "", "exit_code": 0, "approval": "Command required approval (delete) and was approved by the user."}', 1795165209, 'call_l2', 'terminal');
INSERT INTO messages (id, session_id, role, content, timestamp) VALUES (6, 'l-cli-1', 'assistant', 'Removed a.txt. Anything else?', 1795165212);
INSERT INTO messages (id, session_id, role, content, timestamp) VALUES (7, 'l-cli-1', 'user', 'No, that is all.', 1795165300);
INSERT INTO messages (id, session_id, role, content, timestamp) VALUES (8, 'l-cli-1', 'assistant', 'Goodbye.', 1795165305);
