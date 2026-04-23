from __future__ import annotations

from .codex_worker import CodexWorker
from .models import DispatchResult
from .router import BridgeRouter, IncomingMessage
from .store import BridgeStore


def dispatch_once(db_path: str, codex_bin: str, incoming: IncomingMessage) -> DispatchResult:
    store = BridgeStore(db_path)
    try:
        worker = CodexWorker(codex_bin=codex_bin)
        router = BridgeRouter(store, worker)
        return router.handle_message(incoming)
    finally:
        store.close()
