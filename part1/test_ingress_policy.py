"""Static nginx policy regression. It is not nginx -t or a running rate-limit test."""
from pathlib import Path
import re
from unittest import TestCase

ROOT=Path(__file__).resolve().parent/"deploy"
def config():
    return (ROOT/"nginx"/"axon.conf.template").read_text("utf-8")
def directives():
    # Remove comments only, preserve literal regex and nginx variable syntax.
    return "\n".join(line.split("#",1)[0] for line in config().splitlines())

class IngressPolicy(TestCase):
    def test_existing_chat_mutation_uses_ip_bucket_but_polling_has_empty_key(self):
        text=directives()
        mapping=re.search(r"map\s+\$request_method\s+\$axon_chat_write_key\s*\{([^}]+)\}",text)
        self.assertIsNotNone(mapping)
        entries=dict(re.findall(r"(\w+)\s+([^;]+);",mapping.group(1)))
        self.assertEqual(entries,{"GET":'""',"HEAD":'""',"OPTIONS":'""',"default":"$binary_remote_addr"})
        self.assertRegex(text,r"limit_req_zone\s+\$axon_chat_write_key\s+zone=axon_chat_write:10m\s+rate=30r/m;")
        self.assertRegex(text,r"limit_req_status\s+429;")

    def test_message_and_creation_location_buckets_distinct(self):
        text=directives()
        locations=re.findall(r"location\s+~\s+(\S+)\s*\{([^}]+)\}",text)
        by_zone={re.search(r"limit_req\s+zone=(\w+)",body).group(1):(regex,body)
                 for regex,body in locations if re.search(r"limit_req\s+zone=(\w+)",body)}
        writes,body=by_zone["axon_chat_write"];creation,_=by_zone["axon_chats"]
        for path in ("/api/example/chats/f8c1a7a6-cfe7-40fd-b593-3a1e7a80ce44","/api/second/chats/synthetic-id"):
            self.assertTrue(re.fullmatch(writes,path));self.assertFalse(re.fullmatch(creation,path))
        for path in ("/api/example/chats",):
            self.assertTrue(re.fullmatch(creation,path));self.assertFalse(re.fullmatch(writes,path))
        # Do not widen matching to case management, history diagnostics or unrelated subroutes.
        for path in ("/api/example/part1/chats","/api/example/cases/a","/api/example/chats/x/more","/_health/ready"):
            self.assertFalse(re.fullmatch(writes,path))
        self.assertIn("limit_req zone=axon_chat_write burst=10 nodelay;",body)
        self.assertIn("proxy_pass http://axon_app;",body)

    def test_bounded_calendar_and_room_night_reads_share_report_bucket(self):
        text=directives()
        locations=re.findall(r"location\s+~\s+(\S+)\s*\{([^}]+)\}",text)
        reports=[(pattern,body) for pattern,body in locations if "limit_req zone=axon_reports" in body]
        self.assertEqual(len(reports),1)
        pattern,body=reports[0]
        for path in ("/api/demo/part1/summary","/api/demo/part1/inventory/calendar","/api/demo/part1/room-nights"):
            self.assertTrue(re.fullmatch(pattern,path),path)
        for path in ("/api/demo/part1/inventory/holds","/api/demo/part1/availability/ask","/api/demo/chats/a"):
            self.assertFalse(re.fullmatch(pattern,path),path)
        self.assertIn("proxy_pass http://axon_app;",body)

    def test_no_client_token_or_query_in_rate_key_or_access_log(self):
        text=directives()
        self.assertIn('log_format axon',text)
        log=text.split("log_format axon",1)[1].split(";",1)[0]
        self.assertIn("$uri",log)
        for private in ("$args","$request_uri","$http_authorization","$http_cookie","$request_body"):
            self.assertNotIn(private,log)
        self.assertIn("proxy_set_header X-Forwarded-Proto https;",text)

    def test_build_context_excludes_private_agent_files_and_observations_not_sources(self):
        patterns=set((ROOT/"Dockerfile.dockerignore").read_text("utf-8").splitlines())
        self.assertTrue({".claude","**/.claude","**/.env","**/.env.*",
                         "part1/research/**/gemini-live-smoke.json","part1/research/**/results.json"}<=patterns)
        self.assertNotIn("part1/src",patterns)
        self.assertNotIn("part1/research",patterns)
        self.assertNotIn("part1/research/**",patterns)
