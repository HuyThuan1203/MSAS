"""output_channel example. The host injects `fetch`; the host allowlist in the manifest is enforced by ctx.fetch."""
import json


class Webhook:
    def __init__(self, ctx):
        self.ctx = ctx

    def handle(self, kind, payload):
        token = self.ctx.secret('WEBHOOK_TOKEN')            # declared in the manifest; any other name is refused
        rec = payload.get('record', {})
        body = json.dumps({'series': payload.get('key'), 'signal': rec}, separators=(',', ':'))
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        self.ctx.fetch(self.ctx.config['endpoint'], 3.0, body=body, headers=headers)


def create(ctx):
    return Webhook(ctx)
