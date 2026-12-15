"""storage_export example: one JSON line per signal / closed candle, filesystem scope enforced by ctx.path."""
import json


class JsonlExport:
    def __init__(self, ctx):
        self.ctx = ctx
        self.file = ctx.path(f"{ctx.config['dir']}/{ctx.config['filename']}")   # raises PermissionDenied on escape
        self.file.parent.mkdir(parents=True, exist_ok=True)

    def handle(self, kind, payload):
        line = json.dumps({'kind': kind, 'data': payload}, separators=(',', ':'), sort_keys=True)
        with open(self.file, 'a', encoding='utf-8') as fh:
            fh.write(line + '\n')


def create(ctx):
    return JsonlExport(ctx)
