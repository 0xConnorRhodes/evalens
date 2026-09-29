_CAMDB_COMMANDS = {'research', 'bom', 'compatibility-report', 'ccq-report', 'equivalents', 'filter', 'review', 'hcl-sync'}

def _camdb_completer(*args):
    if len(args) == 2:
        cmd = args[1].command
        if cmd is None or not cmd.args or getattr(cmd.args[0], 'value', cmd.args[0]) != 'camdb':
            return set()
        prefix = cmd.prefix
    else:
        prefix = args[0]
        words = args[1].lstrip().split()
        if not words or words[0] != 'camdb':
            return set()
    return {c for c in _CAMDB_COMMANDS if c.startswith(prefix)}

completer add camdb _camdb_completer
