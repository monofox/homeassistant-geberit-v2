from argparse import ArgumentParser, ArgumentDefaultsHelpFormatter, Namespace

def parse_args() -> Namespace:
    parser = ArgumentParser(formatter_class=ArgumentDefaultsHelpFormatter, 
        description='Do something....')
    
    parser.add_argument('-v', '--verbose', action='count', default=3)
    
    con_group = parser.add_argument_group('connection parameters')
    con_group.add_argument('-t', '--timeout', dest='timeout', required=False, default=5.0, type=float, metavar='SEC',
        help='BLE connect/discover timeout in seconds')
    con_group.add_argument('-i', '--interface', dest='adapter', required=False, default='hci0',
        help='BLE host adapter number to use')
    
    dev_group = parser.add_argument_group('device parameters')
    dev_group.add_argument('-d', '--dev', dest='device', required=False,
        help='BLE device address to connect (hex format, can be separated by colons)')
    dev_group.add_argument('-s', '--service-uuid', dest='service_uuid', required=False,
        help='''In "client" mode - service UUID used for scanning of potential devices.
        In "server" mode - service UUID used to provide read/write GATT characteristics. ''')

    cmd_group = parser.add_argument_group('commands (after connect+unlock)')
    cmd_group.add_argument('--inventory', dest='inventory', action='store_true',
        help='list all data points (id, type, range, description)')
    cmd_group.add_argument('--read', dest='reads', action='append', type=int,
        default=[], metavar='DPID', help='read data point DPID (repeatable)')
    cmd_group.add_argument('--write', dest='writes', action='append',
        default=[], metavar='DPID:HEX', help='write HEX bytes to DPID (repeatable)')
    cmd_group.add_argument('--notify', dest='notifies', action='append',
        default=[], metavar='DPID[:INST]',
        help='enable notifications on DPID (repeatable; :INST for one instance)')
    cmd_group.add_argument('--notify-all', dest='notify_all', action='store_true',
        help='enable notifications on every notifiable data point')
    cmd_group.add_argument('--listen', dest='listen', action='store_true',
        help='stay connected and print incoming notification frames')

    args = parser.parse_args()
    client_checks(parser, args)

    parsed_writes = []
    for w in args.writes:
        try:
            dpid_s, hex_s = w.split(':', 1)
            parsed_writes.append((int(dpid_s), bytes.fromhex(hex_s)))
        except ValueError:
            parser.error(f'invalid --write value {w!r}, expected DPID:HEX')
    args.writes = parsed_writes

    parsed_notifies = []
    for n in args.notifies:
        try:
            if ':' in n:
                dpid_s, inst_s = n.split(':', 1)
                parsed_notifies.append((int(dpid_s), int(inst_s)))
            else:
                parsed_notifies.append((int(n), None))
        except ValueError:
            parser.error(f'invalid --notify value {n!r}, expected DPID[:INST]')
    args.notifies = parsed_notifies

    if args.notify_all:
        args.listen = True
    if args.notifies:
        args.listen = True

    return args

def client_checks(parser: ArgumentParser, args: Namespace):
    if not args.device and not args.service_uuid:
        parser.error('at least one of -d/--dev and -s/--service-uuid required')
