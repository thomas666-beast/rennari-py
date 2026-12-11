# __NAME__

A Rennari lite project.

## Run

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python server.py
```

In another terminal, from the same folder and with the same virtual environment:

```sh
python client.py
```

## Configuration

`__SERVER_CONFIG__` and `__CLIENT_CONFIG__` are private YAML files that already hold the same generated `TOKEN_APP`. They are readable by you only and listed in `.gitignore`. Never commit them, put the token in a URL, an environment variable or a command-line argument.

- **Browsers:** Set `SERIALIZER: json` in both files, add your site to `ALLOWED_ORIGINS`, and let browsers send the token in a first `auth` frame instead of a header. Serve the page and the socket over TLS.
- **Recovery:** Set `RECOVERY: true` on the server to let a reconnecting client receive the frames it missed.

## Layout

- `server.py`: the server and its event handlers
- `client.py`: the client
- `config.py`: loads the YAML files
