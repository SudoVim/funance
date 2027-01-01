Conventions
===========

These shapes show up across apps. Match them when you edit a module that
already uses them.

Where a click runs
------------------

Django admin at ``/admin`` (no trailing slash) is the operational UI
for apply buttons and allocation edits. The React app in
``~/projects/funance-ui`` is the other client of this API.
Admin classes subclass ``django_helpers.admin.DHModelAdmin``. A button is
a name in ``change_actions`` and a method of that name on the admin class.
The method loads the object and calls a module-level function.

List columns such as ``position_value|dollars`` are django-helpers
formatters. They are not model fields.

Background work is django-rq. Queues are ``default`` and ``low`` in
``funance/settings.py``. Jobs use ``@job`` and ``.delay()``. Celery is
installed and unused. ``run_scheduler`` calls ``register_schedules`` in
``funance/schedules.py`` to register recurring cron jobs (see pattern id
``fund-template-auto-sync``).

Domain functions
----------------

``funds/funds.py``, ``funds/portfolio/portfolio.py``, and
``holdings/account.py`` keep domain functions at module level. The first
parameter is the model instance and is named ``self``, including the RQ
jobs. ``create_new_versions`` in ``funds/portfolio/portfolio.py`` already
uses ``portfolio``. Leave the other names as they are unless the change
you are making already renames them.

Money
-----

Money is ``Decimal``. Most money columns are ``max_digits=32``,
``decimal_places=8``. Cash totals use 4 decimal places. Parsers quantize
prices to 8 places.

Prefetch
--------

Prefetch before walking ``position_value``, confidence, or portfolio
totals. Models expose ``Prefetch`` classes built with
``django_helpers.prefetch`` and combined with ``|``.

``FundVersionAllocation.Prefetch`` is the class
``FuncVersionAllocationPrefetch`` in ``funds/prefetch.py``. The name is
misspelled. Pattern id ``misspelled-allocation-prefetch``. Leave the class
name in place.

Reporting
---------

``funance/reporting.py`` lists reporting applications. Each id names one
function. That function is the source of truth for the application's
facts. Call it, or ``report_for(application)``. A fact it does not
return is added to that function, with a test. Do not assemble a second
report. Pattern id ``reporting-application``.

``portfolio_version`` is
``funds.portfolio.version_summary.portfolio_version_report``. See
:doc:`portfolio`.

Deploy image
------------

The image runs gunicorn on port 8005 and serves admin static with
WhiteNoise when ``DEBUG`` is off. That command writes an access line per
request. An unhandled exception is written to stderr with its traceback,
and admins are not mailed. Compose overrides ``web`` back to
``runserver``, and ``DEBUG`` on keeps Django's console logging.
``GET /healthz`` returns 200 when the process can serve requests. It
does not require authentication, and it does not depend on
``ALLOWED_HOSTS`` matching the probe Host. ``/admin`` stays the admin
entry point. Pattern id ``healthz-readiness``.
``SECRET_KEY``, ``DEBUG``, ``ALLOWED_HOSTS``, the database
password, and the Redis URL come from the environment. With ``DEBUG``
off, a blank ``SECRET_KEY`` or database password refuses to start.
Pattern id ``deploy-env``.

Compose starts Elasticsearch 8.13.0 with security off so a fresh pull
answers ``http://elastic:9200``. Pattern id ``elasticsearch-http``.

Patterns catalog
----------------

A non-obvious pattern is a markdown file in ``docs/patterns/``, copied
from ``docs/patterns/_template.md``. This Sphinx tree names the ids so
they can be found. The note file is the behavior. Use it, and update it
in the same change. Review of that change is where it gets corrected.
