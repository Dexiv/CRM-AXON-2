"""No-network unit tests of categorical model and worker observations."""
from contextlib import redirect_stdout
from datetime import datetime,timedelta,timezone
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import stand_channels as provider
from channel_loop import process_observation,LoopStatus
from telegram_poll import PollStatus,StatusBox


class ModelMetadata(TestCase):
    def tearDown(self):
        provider.reset_model_observations()

    def test_metadata_only_and_disk_bound(self):
        private="PRIVATE-SYNTHETIC-KEY-OR-PROMPT"
        with TemporaryDirectory() as folder:
            path=Path(folder)/"ops.jsonl"
            with patch.object(provider,"TRACE_FILE",path),patch.dict(provider.TRACE,{"on":True}),patch.dict(os.environ,{"AXON_LOCAL":"1"}),redirect_stdout(StringIO()) as stream:
                provider.note_model_call(lambda:{"outcome":private,"key":private,"prompt":private},monotonic())
                self.assertNotIn(private,stream.getvalue())
                self.assertNotIn(private,path.read_text("utf8"))
                before=path.stat().st_size
                self.assertEqual(provider.LAST_MODEL_CALL["outcome"],"unknown")
                with patch.object(provider,"TRACE_LIMIT",before):
                    provider.note_model_call(lambda:{"outcome":"quota"},monotonic())
                self.assertEqual(path.stat().st_size,before)

    def test_observations_are_single_tenant_only(self):
        provider.reset_model_observations()
        one=SimpleNamespace(pk="tenant-one"); other=SimpleNamespace(pk="tenant-two")
        budget=provider.ModelBudget(1); budget.take()
        with patch.dict(provider.MODEL_RUNTIME,{"provider":"gemini","model":"private-name","budget":budget}),patch.dict(os.environ,{"AXON_MODEL_ORGS":"tenant-one"}),redirect_stdout(StringIO()):
            provider.note_model_call(lambda:{"outcome":"timeout"},monotonic())
            seen=provider.model_observations(one)
            self.assertEqual(seen["adapter_invocations"],1)
            self.assertEqual(seen["reserved_submissions"],1)
            self.assertIsNone(provider.model_observations(other))
            self.assertNotIn("private-name",str(seen))
            with patch.dict(os.environ,{"AXON_MODEL_ORGS":"tenant-one,tenant-two"}):
                self.assertIsNone(provider.model_observations(one))


class WorkerObservation(TestCase):
    def test_no_registry_means_different_local_and_server_status(self):
        self.assertEqual(process_observation(None,local=True,enabled=True),"not_started")
        self.assertEqual(process_observation(None,local=False,enabled=True),"unobserved")
        self.assertEqual(process_observation(None,local=False,enabled=False),"disabled")

    def test_heartbeat_and_errors(self):
        now=datetime.now(timezone.utc)
        alive=SimpleNamespace(is_alive=lambda:True)
        dead=SimpleNamespace(is_alive=lambda:False)
        loop=StatusBox(LoopStatus,running=True,last_run_at=(now-timedelta(seconds=1)).isoformat())
        poll=StatusBox(PollStatus,running=True,last_poll_at=(now-timedelta(seconds=1)).isoformat())
        runtime=SimpleNamespace(stop_event=SimpleNamespace(is_set=lambda:False),threads=[alive,alive],
                                loop=SimpleNamespace(status=loop),poller=SimpleNamespace(status=poll))
        def obs():return process_observation(runtime,local=True,enabled=True,now=now)
        self.assertEqual(obs(),"observed")
        loop.update(last_run_at=(now-timedelta(seconds=100)).isoformat())
        self.assertEqual(obs(),"stale")
        loop.update(last_error="database_unavailable")
        self.assertEqual(obs(),"degraded")
        runtime.threads=[dead,alive]
        self.assertEqual(obs(),"stopped")
