-- Synthetic T3 Code statev2.sqlite fixture. Built at test time; never committed as a database.
-- Table and column names follow the public T3 Code v2 projection migrations (see docs/extraction.md);
-- only the columns the reader selects are created. All ids, paths and names are made up.
CREATE TABLE orchestration_v2_projection_threads (thread_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, payload_json TEXT NOT NULL);
CREATE TABLE orchestration_v2_projection_messages (message_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, role TEXT NOT NULL, payload_json TEXT NOT NULL);
CREATE TABLE orchestration_v2_projection_provider_threads (provider_thread_id TEXT PRIMARY KEY, thread_id TEXT, payload_json TEXT NOT NULL);
INSERT INTO orchestration_v2_projection_threads (thread_id, project_id, created_at, updated_at, payload_json) VALUES ('thread-o', 'p1', '2026-11-10T08:00:00.000Z', '2026-11-10T08:10:00.000Z', '{"branch":"old/branch","createdBy":"user","id":"thread-o","lineage":{"parentThreadId":null,"relationshipToParent":null,"rootThreadId":"thread-o"},"worktreePath":"/home/user/src/legacy"}');
INSERT INTO orchestration_v2_projection_messages (message_id, thread_id, role, payload_json) VALUES ('m-o1', 'thread-o', 'user', '{"createdAt":"2026-11-10T08:00:00.000Z","createdBy":"user","id":"m-o1","role":"user","text":"x"}');
INSERT INTO orchestration_v2_projection_messages (message_id, thread_id, role, payload_json) VALUES ('m-o2', 'thread-o', 'user', '{"createdAt":"2026-11-10T08:05:00.000Z","createdBy":"user","id":"m-o2","role":"user","text":"y"}');
INSERT INTO orchestration_v2_projection_provider_threads (provider_thread_id, thread_id, payload_json) VALUES ('pt-o', 'thread-o', '{"id":"pt-o","nativeThreadRef":{"driver":"claudeAgent","nativeId":"s-old-native"}}');
