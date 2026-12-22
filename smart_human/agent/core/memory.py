"""Per-user memory (00_SYSTEM §8; T2 §7.5): answers, messages sent, open questions, follow-ups, feedback.

Written only by the outbox and feedback nodes, never by T2 or an LLM. Until those exist every user starts empty and
reads return empty lists (T2 D6). File store now (one JSONL per kind under <memory>/<user>/); Firestore is a placeholder.
"""
from smart_human.agent.core.errors import NotConfigured
from smart_human.agent.core.store import open_store

KINDS = ("answers", "messages_sent", "open_questions", "follow_ups", "feedback")
DATE_FIELDS = ("date", "sent_at", "asked_at", "at", "created_at")


class Memory:
    def __init__(self, store, user_id):
        self.store, self.user_id = store, user_id

    def read(self, kind, cutoff=None):
        if kind not in KINDS:
            raise ValueError(f"memory kind {kind} (one of {', '.join(KINDS)})")
        rows = self.store.read_jsonl(f"{self.user_id}/{kind}.jsonl")
        if cutoff:
            rows = [r for r in rows if not any(str(r.get(f) or "")[:10] > cutoff for f in DATE_FIELDS if r.get(f))]
        return rows

    def append(self, kind, row):
        """For the outbox and feedback nodes (and tests); never for an LLM."""
        if kind not in KINDS:
            raise ValueError(kind)
        self.store.append_jsonl(f"{self.user_id}/{kind}.jsonl", row)


def open_memory(uri, user_id):
    if str(uri).startswith("firestore"):
        raise NotConfigured("firestore memory store not built yet: set [agent] memory to a folder")
    return Memory(open_store(uri), user_id)
