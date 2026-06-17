_CAMDB_COMMANDS = {'research', 'bom', 'compatibility-report', 'filter', 'review', 'hcl-sync'}

def _camdb_completer(*args):
    if len(args) == 2:
        prefix = args[1].command.prefix if args[1].command else ''
    else:
        prefix = args[0]
    return {c for c in _CAMDB_COMMANDS if c.startswith(prefix)}

completer add camdb _camdb_completer
