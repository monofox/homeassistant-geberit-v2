from . import cli
from .core import GeberitAquaService
import logging
import asyncio

class Main():
    
    def __init__(self, args: cli.Namespace):
        self.args = args
        self.task = None

    def start(self):
        try:
            logging.debug(f'Running: {self.args}')
            gas = GeberitAquaService(self.args.device, self.args.timeout,
                                     self.args.adapter, self.args.reads,
                                     self.args.writes, self.args.notifies,
                                     self.args.inventory, self.args.notify_all,
                                     self.args.listen)
            asyncio.run(gas.start())

        # KeyboardInterrupt causes bluetooth to disconnect, 
        # but still a exception would be printed here
        except KeyboardInterrupt:
            logging.debug('Exit due to KeyboardInterrupt')


def launch():
    args = cli.parse_args()
    logLevel = logging.INFO
    if args.verbose >= 4:
        logLevel = logging.DEBUG
    elif args.verbose >= 3:
        logLevel = logging.INFO
    elif args.verbose >= 2:
        logLevel = logging.WARNING
    elif args.verbose >= 1:
        logLevel = logging.ERROR
    else:
        logLevel = logging.CRITICAL
    logging.basicConfig(level=logLevel)
    Main(args).start()