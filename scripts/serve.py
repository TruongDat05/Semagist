"""Start one Semagist process with an explicitly selected environment file."""
import argparse
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--environment', choices=('development', 'beta', 'production'), required=True)
    parser.add_argument('--env-file', required=True)
    parser.add_argument('--port', type=int)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    env_file = Path(args.env_file).resolve()
    if not env_file.is_file():
        parser.error('The selected environment file does not exist.')
    os.umask(0o077)
    from scripts.deployment_env import select_environment, protect_database
    values = select_environment(env_file)
    port = args.port if args.port is not None else {'development': 8002, 'beta': 8000, 'production': 8001}[args.environment]
    if not 1 <= port <= 65535:
        parser.error('Invalid port.')
    if args.environment == 'production':
        if env_file.stat().st_mode & 0o077:
            parser.error('Production env file must be private: chmod 600 the selected file.')
        if not values.get('WEB_DIST_PATH') or not values.get('DB_PATH'):
            parser.error('Production must explicitly configure WEB_DIST_PATH and DB_PATH.')
        website = (root / values['WEB_DIST_PATH']).resolve()
        if website == (root / 'web/dist').resolve() or not (website / 'index.html').is_file():
            parser.error('Build an isolated production website before startup.')
    from backend.app.core.config import get_settings
    settings = get_settings()
    if settings.app.environment != args.environment:
        parser.error('APP_ENVIRONMENT does not match --environment (also check exported variables).')
    if args.environment != 'development':
        if settings.mock_providers:
            parser.error('MOCK_PROVIDERS must be false for public deployment.')
        database = Path(settings.db_path)
        try:
            protect_database(database, args.environment)
        except ValueError as exc:
            parser.error(str(exc))
    import logging
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)
    import uvicorn
    uvicorn.run('backend.app.main:app', host='127.0.0.1', port=port, workers=1,
                reload=args.environment == 'development', proxy_headers=False,
                access_log=False, timeout_graceful_shutdown=25)


if __name__ == '__main__':
    main()
