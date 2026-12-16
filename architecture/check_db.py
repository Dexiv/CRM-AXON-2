"""Run the schema and checks in a new disposable, loopback-only PostgreSQL cluster."""
import argparse
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import sys
from functools import partial
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from architecture.races import exercise
from architecture import roundtrip


def check(bin_dir):
    sql = Path(__file__).resolve().parent / 'db'
    env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
    env.update(PGPASSWORD=secrets.token_urlsafe(36), PGCLIENTENCODING='UTF8', LC_ALL='C')
    with tempfile.TemporaryDirectory(prefix='axon-check-') as root:
        def run(tool, *args, **kwargs):
            exe = str(Path(bin_dir, tool)) if bin_dir else tool
            kwargs.setdefault('stdout', subprocess.PIPE if tool=='psql' else subprocess.DEVNULL)
            result = subprocess.run([exe, *args], cwd=root, env=env, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **kwargs)
            if result.stdout:
                print(result.stdout.decode('utf-8', 'replace').strip())
            result.check_returncode()

        with (Path(root)/'init.pass').open('x') as f:
            f.write(env['PGPASSWORD']+'\n')
        run('initdb', '-D', 'pg', '-U', 'axon_check', '-E', 'UTF8', '--locale=C',
            '-A', 'scram-sha-256', '--pwfile=init.pass', '--no-sync', stdout=subprocess.DEVNULL)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = str(sock.getsockname()[1])
        try:
            run('pg_ctl', 'start', '-D', 'pg', '-l', 'test.log', '-w', '-t', '20',
                '-o', f"-h 127.0.0.1 -p {port}" + ("" if os.name=="nt" else " -k ''"))
        except subprocess.CalledProcessError:
            if (Path(root)/'test.log').exists():
                print((Path(root)/'test.log').read_text(errors='replace')[-1500:])
            raise
        try:
            for name in ('schema.sql', 'checks.sql'):
                shutil.copyfile(sql/name, Path(root)/name)
            run('psql', '-X', '-h', '127.0.0.1', '-p', port, '-d', 'postgres',
                '-U', 'axon_check', '-v', 'ON_ERROR_STOP=1', '-q', '-c', 'SHOW server_version',
                '-f', 'schema.sql', '-f', 'checks.sql')
            exercise([str(Path(bin_dir, 'psql')) if bin_dir else 'psql',
                      '-X','-qAt','-h','127.0.0.1','-p',port,'-d','postgres',
                      '-U','axon_check','-v','ON_ERROR_STOP=1'],root,env,
                     getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            # Use a separate database so the two-session tests stay independent.
            run('psql','-X','-h','127.0.0.1','-p',port,'-U','axon_check','-d','postgres',
                '-c','CREATE DATABASE replay TEMPLATE postgres')
            db = partial(roundtrip.execute,
                         [str(Path(bin_dir, 'psql')) if bin_dir else 'psql',
                          '-X','-qAt','-h','127.0.0.1','-p',port,'-d','replay',
                          '-U','axon_check','-v','ON_ERROR_STOP=1'],
                         root,env,getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            roundtrip.save(db)
            run('pg_ctl', 'restart', '-D', 'pg', '-l', 'test.log', '-w', '-t', '20', '-m', 'fast')
            roundtrip.recover(db)
        finally:
            run('pg_ctl', 'stop', '-D', 'pg', '-m', 'fast', '-w')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--bin', help='PostgreSQL binaries when not on PATH')
    check(parser.parse_args().bin)

