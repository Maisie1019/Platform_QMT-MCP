"""Create a safe environment example only when it does not already exist."""

from pathlib import Path


def main():
    path = Path(__file__).resolve().parent / '.env.example'
    if path.exists():
        print('Environment example already exists. Prefer config.local.json; .env is not loaded automatically.')
        return
    with path.open('x', encoding='utf-8') as stream:
        stream.write('QUANTMCP_TRANSPORT=stdio\nQUANT_WORKSPACE=E:/quantcode\nQUANTMCP_TRADING_MODE=paper\nQMT_ACCOUNT_ID=\nQMT_SIMULATION_CONFIRMED=false\n')
    print(str(path))


if __name__ == '__main__':
    main()
