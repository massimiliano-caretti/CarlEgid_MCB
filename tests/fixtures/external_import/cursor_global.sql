-- Cursor's globalStorage/state.vscdb (composer / agent chats), as tests/unit/integrations/test_external_history.py loads it
CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB);
CREATE TABLE cursorDiskKV (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB);
INSERT INTO cursorDiskKV VALUES ('composerData:c-inline', '{"composerId":"c-inline","name":"Rename the module","createdAt":1792419000000,"lastUpdatedAt":1792419600000,"conversation":[{"type":1,"bubbleId":"b1","text":"Rename utils to helpers"},{"type":2,"bubbleId":"b2","text":"Done, the api_key=abcdef123456 stays out of the code."}]}');
INSERT INTO cursorDiskKV VALUES ('composerData:c-split', '{"composerId":"c-split","createdAt":1792500000000,"lastUpdatedAt":1792500300000,"fullConversationHeadersOnly":[{"bubbleId":"x1","type":1},{"bubbleId":"x2","type":2},{"bubbleId":"missing","type":2}]}');
INSERT INTO cursorDiskKV VALUES ('bubbleId:c-split:x1', '{"type":1,"text":"Write a test for the cache"}');
INSERT INTO cursorDiskKV VALUES ('bubbleId:c-split:x2', '{"type":2,"text":"Here is the test.","richText":"{\"root\":{}}"}');
INSERT INTO cursorDiskKV VALUES ('composerData:c-garbage', 'this is not json');
INSERT INTO cursorDiskKV VALUES ('composerData:c-empty', '{"composerId":"c-empty","conversation":[]}');
