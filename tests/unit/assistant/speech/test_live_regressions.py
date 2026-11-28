"""
Regressions found by using CarlEgid for real (5 October 2026):
  - speech-to-text crashed with PyAV >= 15 ("open() got an unexpected keyword argument 'metadata_errors'");
  - text_to_audio with voice "default" (or any unknown name) failed instead of using the default voice;
  - indexing a chat deleted while its embeddings were computed raised a FOREIGN KEY error.
"""

import asyncio
import shutil
import subprocess

import pytest

from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_browser_audio_is_decoded_without_faster_whisper_decoder(tmp_path):
    from engine.assistant.speech.speech_to_text import SAMPLE_RATE, _decode_with_pyav, decode_audio
    webm = tmp_path / "tone.webm"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    "-c:a", "libopus", str(webm)], check=True)
    data = webm.read_bytes()
    samples = decode_audio(data)
    assert samples.dtype.name == "float32" and abs(samples.size - SAMPLE_RATE) < SAMPLE_RATE * 0.1
    assert abs(_decode_with_pyav(data).size - samples.size) < SAMPLE_RATE * 0.05


def test_unknown_voice_falls_back_to_the_default(tmp_path):
    from types import SimpleNamespace
    from engine.assistant.speech.text_to_speech import TextToSpeech
    voice_file = tmp_path / "it_IT-paola-medium.onnx"
    voice_file.write_bytes(b"x")
    settings = SimpleNamespace(tts_default_voice="paola", tts_voices={"paola": voice_file, "missing": tmp_path / "nope.onnx"})
    tts = TextToSpeech.__new__(TextToSpeech)
    tts._settings = settings
    assert tts.resolve_voice(None) == "paola"
    assert tts.resolve_voice("default") == "paola"
    assert tts.resolve_voice("missing") == "paola"          # configured but the file is not there
    assert tts.resolve_voice("paola") == "paola"


class _SlowEmbeddings:
    """Deletes the chat while the embeddings are being computed (the race seen in the log)."""
    def __init__(self, store, conversation_id):
        self.store, self.conversation_id = store, conversation_id

    async def embed(self, model, texts):
        self.store.delete_conversation(self.conversation_id)
        return [[0.1, 0.2, 0.3] for _ in texts]


def test_indexing_a_chat_deleted_meanwhile_does_not_fail(tmp_path):
    from engine.memory.conversation_recall import ConversationRecall
    database = Database(tmp_path / "carlegid.db")
    try:
        store = ConversationStore(database)
        conversation_id = store.create_conversation(user_id="alice")["id"]
        store.add_message(conversation_id, "user", "question")
        store.add_message(conversation_id, "assistant", "answer")
        recall = ConversationRecall(database, _SlowEmbeddings(store, conversation_id), "fake")
        asyncio.run(recall.index_pending(conversation_id))
        assert database.query("SELECT COUNT(*) AS n FROM conversation_exchanges")[0]["n"] == 0
    finally:
        database.close()


def test_summary_of_a_deleted_chat_is_not_saved(tmp_path):
    from collections import OrderedDict

    from engine.memory.short_term_memory import ShortTermMemory
    database = Database(tmp_path / "carlegid.db")
    try:
        store = ConversationStore(database)
        conversation_id = store.create_conversation(user_id="alice")["id"]
        memory = ShortTermMemory.__new__(ShortTermMemory)
        memory._db, memory._checked = database, OrderedDict()
        memory._save_summary(conversation_id, "summary", 3)                 # chat exists: saved
        store.delete_conversation(conversation_id)
        memory._save_summary(conversation_id, "late summary", 5)            # deleted meanwhile: no error, nothing saved
        assert database.query("SELECT COUNT(*) AS n FROM conversation_summaries")[0]["n"] == 0
    finally:
        database.close()


def test_same_message_saved_twice_keeps_latest_content(tmp_path):
    """Live regression: Stop saved the partial answer and the step save reused its id (UNIQUE constraint failed)."""
    database = Database(tmp_path / "carlegid.db")
    try:
        store = ConversationStore(database)
        conversation_id = store.create_conversation(user_id="alice")["id"]
        store.add_message(conversation_id, "user", "question")
        store.add_message(conversation_id, "assistant", "partial\n\n*[answer interrupted]*", message_id="m1")
        assert len(store.list_messages(conversation_id)) == 2              # cache filled
        saved = store.add_message(conversation_id, "assistant", "complete answer", message_id="m1")
        assert saved["content"] == "complete answer"
        messages = store.list_messages(conversation_id)
        assert [m["content"] for m in messages] == ["question", "complete answer"]
        other = store.create_conversation(user_id="alice")["id"]
        import pytest
        with pytest.raises(ValueError):
            store.add_message(other, "assistant", "x", message_id="m1")
    finally:
        database.close()
