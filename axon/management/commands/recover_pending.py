"""Bounded local recovery. Schedule independently of the channel workers."""
from django.core.management import BaseCommand, CommandError

from axon.models import Organization
from axon.recovery import expire_one


def recover_batch(organization, limit=25, *, stop=None):
    """Each expiry commits independently. An embedded supervisor may stop between claims."""
    if not 1 <= limit <= 500:
        raise CommandError("Invalid batch size")
    count = 0
    while count < limit and (stop is None or not stop.is_set()):
        if not expire_one(organization):
            break
        count += 1
    return count


class Command(BaseCommand):
    help = "Move overdue interpretations to the staff queue. Schedule every 1–2 seconds per organization."

    def add_arguments(self, parser):
        parser.add_argument("organization")
        parser.add_argument("--limit", type=int, default=25)

    def handle(self, **options):
        try:
            count = recover_batch(options["organization"], options["limit"])
        except Organization.DoesNotExist:
            raise CommandError("Unknown or disabled organization") from None
        self.stdout.write(f"recovered {count}")
