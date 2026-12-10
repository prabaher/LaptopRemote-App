"""Background thread and lifecycle controller for the Laptop Remote WebRTC agent."""

from __future__ import annotations

import asyncio
import threading
from typing import Any, Callable

from auth_manager import DeviceStore, PairingManager, PairingSession
from webrtc_agent import WebRTCAgent


class AgentController:
    """Runs WebRTCAgent on a dedicated background thread with graceful start/stop."""

    def __init__(
        self,
        signaling_url: str,
        store: DeviceStore | None = None,
        on_status_change: Callable[[str, str], None] | None = None,
        agent_factory: Callable[..., Any] = WebRTCAgent,
    ) -> None:
        self.signaling_url = signaling_url
        self.store = store if store is not None else DeviceStore()
        self._on_status_change = on_status_change
        self._agent_factory = agent_factory

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._agent: Any = None
        self._status = "stopped"
        self._status_detail = "Remote access stopped"

    @property
    def room_id(self) -> str:
        _, _, derived = self.store.get_or_create_host_identity()
        return derived

    def get_status(self) -> tuple[str, str]:
        with self._lock:
            return self._status, self._status_detail

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def _handle_status(self, state: str, detail: str) -> None:
        with self._lock:
            self._status = state
            self._status_detail = detail
        if self._on_status_change is not None:
            try:
                self._on_status_change(state, detail)
            except Exception:
                pass

    def start(self) -> bool:
        """Start the background WebRTC agent if not already running."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            if not self.signaling_url:
                raise ValueError("Signaling URL is required")

            ready_event = threading.Event()
            self._status = "starting"
            self._status_detail = "Starting remote access..."

            def _runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                agent = self._agent_factory(
                    signaling_url=self.signaling_url,
                    store=self.store,
                    on_status=self._handle_status,
                )
                with self._lock:
                    self._loop = loop
                    self._agent = agent
                ready_event.set()
                try:
                    loop.run_until_complete(agent.run_forever())
                finally:
                    try:
                        loop.run_until_complete(agent.close_peer_connection())
                    except Exception:
                        pass
                    loop.close()
                    with self._lock:
                        self._loop = None
                        self._agent = None
                        self._status = "stopped"
                        self._status_detail = "Remote access stopped"

            self._thread = threading.Thread(target=_runner, name="LaptopRemoteAgent", daemon=True)
            self._thread.start()

        ready_event.wait(timeout=3.0)
        return True

    def stop(self, timeout: float = 5.0) -> bool:
        """Gracefully stop the background WebRTC agent."""
        with self._lock:
            thread = self._thread
            loop = self._loop
            agent = self._agent

        if thread is None or not thread.is_alive():
            self._handle_status("stopped", "Remote access stopped")
            return False

        if loop is not None and agent is not None and not loop.is_closed():
            loop.call_soon_threadsafe(agent.stop)

        thread.join(timeout=timeout)
        with self._lock:
            self._thread = None
        self._handle_status("stopped", "Remote access stopped")
        return True

    def start_pairing(self) -> tuple[PairingSession, dict[str, Any]]:
        """Initiate QR + PIN pairing, syncing with signaling if the agent is running."""
        with self._lock:
            loop = self._loop
            agent = self._agent

        if loop is not None and agent is not None and not loop.is_closed():
            fut = asyncio.run_coroutine_threadsafe(agent.start_pairing_live(), loop)
            session = fut.result(timeout=5.0)
        else:
            manager = PairingManager(self.store, room_id=self.room_id)
            session = manager.start_pairing()

        return session, session.to_qr_payload(self.signaling_url)

    def list_devices(self) -> list[dict[str, Any]]:
        self.store.load()
        return self.store.list_devices()

    def revoke_device(self, device_id: str) -> bool:
        with self._lock:
            loop = self._loop
            agent = self._agent

        if loop is not None and agent is not None and not loop.is_closed():
            fut = asyncio.run_coroutine_threadsafe(agent.revoke_device_live(device_id), loop)
            return bool(fut.result(timeout=5.0))
        return self.store.revoke_device(device_id)

    def remove_all_devices(self) -> int:
        with self._lock:
            loop = self._loop
            agent = self._agent

        if loop is not None and agent is not None and not loop.is_closed():
            fut = asyncio.run_coroutine_threadsafe(agent.remove_all_devices_live(), loop)
            return int(fut.result(timeout=5.0))
        return self.store.remove_all_devices()
