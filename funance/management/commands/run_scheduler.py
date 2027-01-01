from typing import Any

from django_rq.management.commands.rqscheduler import Command as RQCommand
from typing_extensions import override


class Command(RQCommand):
    @override
    def handle(self, *args: Any, **kwargs: Any):
        from funance.schedules import register_schedules

        register_schedules()
        return super(Command, self).handle(*args, **kwargs)
