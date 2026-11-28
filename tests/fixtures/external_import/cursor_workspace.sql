-- Cursor's workspaceStorage/<hash>/state.vscdb (the older chat panel), as tests/unit/integrations/test_external_history.py loads it
CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB);
INSERT INTO ItemTable VALUES ('workbench.panel.aichat.view.aichat.chatdata', '{"tabs":[{"tabId":"tab-1","chatTitle":"Fix the parser","lastSendTime":1792419203247,"bubbles":[{"type":"user","text":"Why does parse() fail on empty input?"},{"type":"ai","rawText":"Because the loop reads index 0 before checking the length."},{"type":"ai","text":"Add a guard at the top."}]},{"tabId":"tab-empty","bubbles":[]},{"bubbles":[{"type":"user","text":"no id"}]}]}');
INSERT INTO ItemTable VALUES ('some.other.key', 'not json');
