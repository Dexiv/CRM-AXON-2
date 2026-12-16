"""The local server must recover abandoned reservations even without another request."""
from datetime import timedelta
from threading import Event
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from tools.local import pending_recovery
from .management.commands import recover_pending
from .models import ChannelDelivery, Message
from .test_api import Lab, NOW
from .test_recovery import Reservations


@override_settings(AXON_FIXTURES=True)
class LocalSupervisorTests(Reservations, Lab, TransactionTestCase):
    def test_independent_connection_recovers_then_stops_on_server_exit(self):
        item = self.interrupted_channel()
        self.now.return_value = NOW + timedelta(seconds=61)
        complete = Event()
        recover = recover_pending.recover_batch

        def observe(*args, **kwargs):
            count = recover(*args, **kwargs)
            if count:
                complete.set()
            return count

        with patch.object(recover_pending, "recover_batch", observe):
            with self.assertRaises(KeyboardInterrupt):
                with pending_recovery(self.org.slug) as worker:
                    self.assertTrue(complete.wait(timeout=5))
                    raise KeyboardInterrupt
        self.assertFalse(worker.is_alive())
        item.refresh_from_db()
        self.assertEqual(item.state, "failed")
        self.assertEqual(item.thread.conversation.mode, "waiting")
        self.assertIsNone(item.thread.conversation.pending_input)
        self.assertEqual(Message.objects.filter(author="system").count(), 1)
        self.assertFalse(ChannelDelivery.objects.exists())
