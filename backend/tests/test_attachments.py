"""Files reach every model in a form it accepts: as they are where the model takes them, otherwise converted (OCR for
images and documents, a transcript for speech, a description of what is heard when there is no speech). The
acceptance table is the Gemini capability table in ``providers/google/model_capabilities.yaml`` (build 2026-12-02):
every Gemini chat model takes images, audio and documents; the image model takes no audio; the embedding model
sees nothing; an unknown model gets images and documents but no audio; the conversation store takes no audio."""
from __future__ import annotations

import base64

import pytest

from app.providers.client import Obj
from app.services import attachments
from app.workflow_inputs import documents, schema

CHAT = "gemini-3.8-flash"
IMAGE_MODEL = "gemini-3.1-flash-image"
EMBEDDING = "gemini-embedding-001"
UNKNOWN = "mystery-model-1"
PNG = b"\x89PNG\r\n\x1a\nfake-image"
PDF = b"%PDF-1.4 fake document"
WAV = b"RIFF0000WAVEfake-audio"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(attachments, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(attachments, "_REFUSED", {})
    monkeypatch.setattr(attachments, "_converted", {})


class _NS:
    pass


class _Client:
    """Document AI OCR, Speech-to-Text and a model that listens (the provider's response shape)."""

    def __init__(self, transcript="Hello, this is the claim line.", heard="Birdsong and wind, no voices."):
        self.calls = []
        self.ocr = _NS()
        self.ocr.process = self._ocr
        self.audio = _NS()
        self.audio.transcriptions = _NS()
        self.audio.transcriptions.complete = self._transcribe
        self.chat = _NS()
        self.chat.complete = self._chat
        self.transcript, self.heard = transcript, heard

    def _ocr(self, model, document):
        self.calls.append(("ocr", model, document["type"]))
        return Obj({"pages": [{"markdown": "Page one text"}, {"markdown": "Page two text"}]})

    def _transcribe(self, model, file):
        self.calls.append(("stt", model, file["file_name"]))
        return Obj({"text": self.transcript})

    def _chat(self, model, messages, **kw):
        self.calls.append(("listen", model, messages[0]["content"][1]["type"]))
        return Obj({"choices": [{"message": {"role": "assistant", "content": self.heard}}]})


def _ref(saved):
    return {"type": "attachment", "upload_id": saved["upload_id"], "filename": saved["filename"],
            "kind": saved["kind"], "mime": saved["mime"]}


# --------------------------------------------------------------------------- kinds and storage
def test_file_kinds_come_from_the_extension():
    assert attachments.kind_of("Photo.PNG") == "image" and attachments.kind_of("memo.m4a") == "audio"
    assert attachments.kind_of("deck.pptx") == "document" and attachments.kind_of("notes.md") == "text"
    assert attachments.kind_of("setup.exe") is None
    assert attachments.kind_of("blob", "audio/x-something") == "audio"  # the MIME type only when no extension fits
    assert attachments.mime_of("a.jpg", "text/plain") == "image/jpeg"
    assert attachments.mime_of("blob", "image/heic; q=1") == "image/heic"
    assert ".mp3" in attachments.accepted_extensions(["audio"]) and ".pdf" not in attachments.accepted_extensions(
        ["audio"])


def test_uploads_are_stored_and_ids_cannot_escape(tmp_path):
    saved = attachments.save("cat.png", PNG)
    assert saved["kind"] == "image" and saved["mime"] == "image/png" and saved["size"] == len(PNG)
    assert attachments._ID_RE.match(saved["upload_id"]) and saved["url"] == f"/uploads/{saved['upload_id']}"
    assert (tmp_path / saved["upload_id"]).read_bytes() == PNG
    assert attachments.load(saved["upload_id"]) == PNG and attachments.exists(saved["upload_id"])
    (tmp_path.parent / "secret.png").write_bytes(b"secret")
    for bad in ("../secret.png", "..\\secret.png", "/etc/passwd", "", "20260101_000000_abcdef12.png/.."):
        assert not attachments.exists(bad)
        with pytest.raises(attachments.AttachmentError):
            attachments.load(bad)
    with pytest.raises(attachments.AttachmentError, match="not a supported file type"):
        attachments.save("setup.exe", b"MZ")
    with pytest.raises(attachments.AttachmentError, match="is empty"):
        attachments.save("empty.txt", b"")
    with pytest.raises(attachments.AttachmentError, match="the limit is"):
        attachments.save("big.pdf", PDF * 100, max_mb=0.001)


# --------------------------------------------------------------------------- the acceptance table
def test_the_acceptance_table_holds():
    native = {"image": "native", "audio": "native", "document": "native", "text": "native"}
    assert attachments.support(CHAT) == native
    assert attachments.support("medium") == native  # an alias of the medium model
    assert attachments.support(CHAT, api="conversations")["audio"] == "text"  # the conversation store takes no audio
    assert attachments.support(IMAGE_MODEL) == {**native, "audio": "text"}
    assert attachments.support(EMBEDDING) == {**native, "image": "text", "audio": "text"}
    assert attachments.support(UNKNOWN) == {**native, "audio": "text"}
    described = attachments.describe_support(CHAT)
    assert described["audio"]["mode"] == "native" and ".wav" in described["audio"]["extensions"]


def test_a_refusal_is_remembered_per_model():
    exc = RuntimeError("400: Image input is not enabled for this model; audio inputs are not supported")
    assert attachments.refused_kinds(exc) == {"image", "audio"}
    assert attachments.refused_kinds("rate limited") == set()
    attachments.remember_refusal(CHAT, attachments.refused_kinds(exc))
    assert attachments.support(CHAT)["image"] == "text" and attachments.support(CHAT)["audio"] == "text"
    assert attachments.support("gemini-3.5-flash-lite")["image"] == "native"  # other models are unaffected


# --------------------------------------------------------------------------- sending
def test_files_go_as_they_are_when_the_model_takes_them():
    client = _Client()
    image, pdf, wav = attachments.save("cat.png", PNG), attachments.save("claim.pdf", PDF), \
        attachments.save("call.wav", WAV)
    text = attachments.save("notes.txt", "Policy P1 — renewal".encode("utf-8"))
    [img] = attachments.chunks_for(client, _ref(image), CHAT)
    assert img == {"type": "image_url", "image_url": "data:image/png;base64," + base64.b64encode(PNG).decode()}
    [doc] = attachments.chunks_for(client, _ref(pdf), EMBEDDING)  # documents are native on every model
    assert doc["type"] == "document_url" and doc["document_name"] == "claim.pdf"
    note, audio = attachments.chunks_for(client, _ref(wav), CHAT)
    assert note == {"type": "text", "text": '[Attached audio: "call.wav".]'}
    assert audio["type"] == "input_audio" and audio["input_audio"]["format"] == "wav"
    [txt] = attachments.chunks_for(client, _ref(text), CHAT)
    assert txt == {"type": "text", "text": '[Attached file: "notes.txt"]\nPolicy P1 — renewal'}
    assert [c[0] for c in client.calls] == ["stt"]  # the audio note checks for speech only


def test_files_go_as_their_text_when_the_model_cannot_take_them():
    client = _Client()
    image, pdf = attachments.save("scan.png", PNG), attachments.save("claim.pdf", PDF)
    [ocr] = attachments.chunks_for(client, _ref(image), EMBEDDING)
    assert ocr["text"].startswith('[Attached image: "scan.png". This model cannot see images, so its text was '
                                  'extracted for you.]\nPage one text\n\nPage two text\n[End of "scan.png".')
    [forced] = attachments.chunks_for(client, _ref(pdf), CHAT, force_text={"document"})
    assert "Its text was extracted for you." in forced["text"]
    attachments.chunks_for(client, _ref(image), EMBEDDING)
    assert [c for c in client.calls if c[0] == "ocr"] == [("ocr", attachments.OCR_MODEL, "image_url"),
                                                         ("ocr", attachments.OCR_MODEL, "document_url")]  # cached
    gone = attachments.chunks_for(client, {"type": "attachment", "upload_id": "20260101_000000_abcdef12.png",
                                           "filename": "old.png"}, CHAT)
    assert gone[0]["text"].startswith("[old.png: The attachment is no longer available")


def test_a_model_that_does_not_listen_gets_the_words_or_what_is_heard():
    wav = attachments.save("call.wav", WAV)
    talking = _Client()
    [words] = attachments.chunks_for(talking, _ref(wav), CHAT, api="conversations")
    assert "It was transcribed to text for you.]\nHello, this is the claim line." in words["text"]
    assert [c[0] for c in talking.calls] == ["stt"]
    silent = _Client(transcript="")
    attachments._converted.clear()
    [heard] = attachments.chunks_for(silent, _ref(wav), IMAGE_MODEL)
    assert "A speech-to-text pass found no speech in it." in heard["text"]
    assert "There is no speech in this recording. What can be heard: Birdsong and wind, no voices." in heard["text"]
    assert "Obj(" not in heard["text"]  # the message content, not the whole response
    assert [c[:2] for c in silent.calls] == [("stt", attachments.TRANSCRIBE_MODEL), ("listen", attachments.LISTEN_MODEL)]
    attachments._converted.clear()
    [note, _audio] = attachments.chunks_for(_Client(transcript=""), _ref(wav), CHAT)
    assert "say there is no speech and describe what you hear instead" in note["text"]


def test_a_refused_kind_is_sent_again_as_text():
    client = _Client()
    image = attachments.save("cat.png", PNG)
    content = [{"type": "text", "text": "What is this?"}, _ref(image)]
    first = attachments.resolve_content(client, content, CHAT)
    assert isinstance(first, list) and first[1]["type"] == "image_url"
    assert attachments.has_attachments([{"role": "user", "content": content}])
    attachments.remember_refusal(CHAT, attachments.refused_kinds("Image input is not enabled"))
    again = attachments.resolve_messages(client, [{"role": "user", "content": content}], CHAT)
    text = again[0]["content"]
    assert isinstance(text, str) and text.startswith("What is this?\n\n[Attached image: \"cat.png\".")
    inline = attachments.resolve_content(client, [{"type": "image_url", "image_url": "data:image/png;base64,AA"}],
                                         EMBEDDING)
    assert inline == "[An image was attached; this model cannot see images.]"
    assert attachments.resolve_content(client, "plain text", CHAT) == "plain text"
    assert not attachments.has_attachments([{"role": "user", "content": "hi"}])


# --------------------------------------------------------------------------- workflow steps
def test_a_workflow_step_gets_the_images_and_recordings_it_reads():
    photo, call, pdf = attachments.save("dent.jpg", PNG), attachments.save("call.mp3", WAV), \
        attachments.save("form.pdf", PDF)
    variables = {
        "photos": [schema.make_ref("lib", "d1", "dent.jpg", "image/jpeg", 10, photo["upload_id"])],
        "recording": schema.make_ref("lib", "d2", "call.mp3", "audio/mpeg", 10, call["upload_id"]),
        "form": schema.make_ref("lib", "d3", "form.pdf", "application/pdf", 10, pdf["upload_id"]),
        "other_photo": schema.make_ref("lib", "d4", "x.png", "image/png", 10, photo["upload_id"]),
        "missing": schema.make_ref("lib", "d5", "gone.png", "image/png", 10, "20260101_000000_abcdef12.png"),
        "claim_id": "C-1",
    }
    step = {"config": {"query_template": "Assess {{photos}} and {{ recording }} for claim {{claim_id}}; "
                                         "the form is {{form}}; also {{missing}}"}}
    got = documents.native_attachments(step, variables)
    assert [(a["filename"], a["kind"]) for a in got] == [("dent.jpg", "image"), ("call.mp3", "audio")]
    assert got[1]["mime"] == "audio/mpeg" and got[0]["upload_id"] == photo["upload_id"]
    assert documents.native_attachments({"config": {"query_template": "Nothing read"}}, variables) == []
