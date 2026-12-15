import json
import socket
import os
import time

# function to send a string to ACT-R with the end of message character
def send(socket_obj, message):
    m = message + chr(4)
    socket_obj.sendall(m.encode('utf-8'))


def send_json(socket_obj, obj):
    send(socket_obj, json.dumps(obj, separators=(",", ":")))


# Read from the stream until the end of message character and then return
# the value decoded from the JSON string

def receive(socket_obj):
    buffer = ''
    while chr(4) not in buffer:
        data = socket_obj.recv(1)
        if not data:
            raise ConnectionError("socket closed")
        buffer += data.decode('utf-8')
    return json.loads(buffer[0:-1])


def connect_to_actr(timeout=30):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        connection = None
        print("[PYTHON] Attempting to connect to ACT-R...")
        try:
            with open(os.path.expanduser("~/act-r-port-num.txt"), 'r') as f:
                port = int(f.readline().strip())
                print(f"[PYTHON] Read port number {port} from ~/act-r-port-num.txt")

            with open(os.path.expanduser("~/act-r-address.txt"), 'r') as f:
                host = f.readline().strip()
            if not host or not 0 < port < 65536:
                raise ValueError("invalid ACT-R connection address or port")

            connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            connection.settimeout(1)
            connection.connect((host, port))
            connection.settimeout(None)
            return connection
        except (OSError, ValueError) as error:
            last_error = error
            print(f"Error connecting to ACT-R: {last_error}")
            if connection is not None:
                connection.close()
            time.sleep(0.25)

    raise ConnectionError(
        f"Could not connect to ACT-R within {timeout} seconds: {last_error}"
    ) from last_error


# ACT-R may still be starting when this companion process is launched.
sock = connect_to_actr()

# Set the name for this ACT-R connection 

send(sock, '{"method":"set-name","params":["Interfacing ACT-R Example"],"id":null}')

# Evaluate the "act-r-version" command 

send(sock, '{"method":"evaluate","params":["act-r-version"],"id":1}')

# Get the response and parse it make sure it
# is a valid response.  The JSON object decodes
# into a dictionary.

message = receive(sock)

if 'id' in message.keys():
    if message['id'] == 1:
        if 'result' in message.keys():
            if message['result']:
                print("ACT-R Version is")
                print(message['result'][0])
            elif 'error' in message.keys():
                e = message['error']
                print("error result: " + e['message'])
            else:
                print("Invalid result")
        else:
            print("Invalid result")
    else:
        print("Result with wrong id:")
        print(message['id'])


# ^^^ Above remains mostly unchanged from: ACT-R/examples/connections/python/simple_actr.py
### NEW STUFF: below here ###

_next_eval_id = 1 


def actr_eval(cmd, model=None, *params):
    global _next_eval_id # i know global is an antipattern but this is simple enough...
    _next_eval_id += 1
    send_json(sock, {
        "method": "evaluate",
        "params": [cmd, model, *params],
        "id": _next_eval_id
    })
    return receive(sock)

# initialize external handlers (this will also register ACT-R commands)
import bfs_handlers as agent_handlers
handlers = agent_handlers.setup(sock, send_json, actr_eval)

# Loop forever reading messages from ACT-R and 
# delegating to handlers

while True:

    message = receive(sock)

    if 'method' in message.keys() and 'params' in message.keys() and 'id' in message.keys():
        if message['method'] == 'evaluate':
            params = message['params'] or []
            priv = params[0] if len(params) > 0 else None
            model = params[1] if len(params) > 1 else None
            args = params[2:] if len(params) > 2 else []

            result = None
            error = None
            try:
                handler = handlers.get(priv)
                if handler is not None:
                    result = handler(args, model)
            except Exception as e:
                error = str(e)

            if message['id']:
                if error:
                    send_json(sock, {
                        "result": None,
                        "error": {"message": error},
                        "id": message['id']
                    })
                else:
                    if result is None:
                        out = []
                    elif isinstance(result, (list, tuple)):
                        out = list(result)
                    else:
                        out = [result]
                    send_json(sock, {
                        "result": out,
                        "error": None,
                        "id": message['id']
                    })
    else:
        print("Unexpected message from ACT-R", message)
