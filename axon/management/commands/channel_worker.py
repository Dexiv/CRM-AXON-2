"""One bounded batch. Run repeatedly under a supervisor."""
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist
from django.core.management import BaseCommand, CommandError

from axon.channels.worker import deliver_one, process_one
from axon.core.common import Conflict


class Command(BaseCommand):
    help = "Process incoming events for one installed channel. Delivery needs an explicit --send."

    def add_arguments(self, parser):
        parser.add_argument("organization")
        parser.add_argument("channel", type=UUID)
        parser.add_argument("--limit", type=int, default=25)
        parser.add_argument("--send", action="store_true")

    def handle(self, **options):
        limit = options["limit"]
        if not 1 <= limit <= 500:
            raise CommandError("Invalid batch size")
        actions = [process_one]
        if options["send"]:
            actions.append(deliver_one)
        for run in actions:
            n = 0
            try:
                while n < limit and run(options["organization"], options["channel"]):
                    n += 1
            except (ValueError, ObjectDoesNotExist, Conflict):
                raise CommandError("Check channel configuration and processing state.") from None
            self.stdout.write(f"{run.__name__} {n}")

