"""The usage report service (telemetry.lineagebox.com): the server side of telemetry.py, run by LineageBox's project.

LineageBoxes whose admins let them send it a short report once a day (docs/telemetry.md). It keeps only the fields
telemetry.FIELDS names, a day's report from each LineageBox for 90 days, then what they add up to, month by month;
never an address. What all of them add up to is a public page. server.py is the web API (behind nginx), countries.py
the address-to-country table it may look the country up in (only when a report asks), stats.html the public page.
`lineagebox telemetry serve` runs it (docs/command-line.md).
"""
