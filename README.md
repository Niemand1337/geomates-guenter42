# geomates
This is a clone of the 'geometry friends' competition that was run at IJCAI for several years. This 2D physical simulation game is intended to challenge autonomous agents in a multi-agent setting.

## Gameplay
Two players -- disc and rectangle -- jointly need to collect diamonds in a 2d platform environment. Players are controlled by one autonomous agent (or human). The disc player has the ability to jump up, while the rectangle can shape its shape by adjusting its height/width ratio. Both players can move left and right and are subject to gravity. Additionally, agents can send messages to the other agents (see below).

Levels are defined in [gameserver/levels.lisp](gameserver/levels.lisp), see there for how to design your own levels.



## Principle of Operation and Control
![alt GUI](image_of_gui.png)
*Image of the Viewer of the Game*

The game is implemented as a server that connects to agents and the viewer using TCP/IP sockets, sending scene information as s-expressions. The viewer is written in JavaScript and should run in any modern web browser.
For convenience when testing, you can connect to the server via Telnet to control an agent. See the documentation inside `gameserver/geomates.lisp` for all the gory details.

Agents are controlled via key codes: a (left), d (right), w (jump, disc only), s (widen shape, rect only), and w (grow shape, rect only). Agents can send messages to each other with `m(...)`, followed by a valid Lisp s-expression. Furthermore, agent can request to quit the current level with q (quitting only occurs when both agents have requested to quit). ACT-R speech output is automatically transformed into a valid message and sent to the other player. In the Viewer game-server console, enter `m disc TEXT` or `m rect TEXT` (for example, `m rect go left`) to send text to an agent as if it were spoken by the other agent. It is delivered on the recipient's next scene update and appears to come from the other player; the ACT-R example feeds its words into the recipient's auditory module. See the comments in `gameserver/geomates.lisp` for more details.

To make the game controllable by Telnet, Telnet has to be switched into byte mode so that keypresses are sent immediately. The game server will do so automatically, causing some protocol traffic that the game server will treat as control attempts. This is why Telnet clients will receive lots of responses, although no key has been pressed.

The next level starts when either all diamonds are collected or the "s"/"skip" message is sent from the Viewer. To jump directly to a level, enter its one-based number in the viewer's **Select level** control, or send `level N` to the game server over its Viewer WebSocket. A valid selection starts the requested level and preserves the diamond totals. Invalid, malformed, or unavailable level numbers are logged and ignored, so the current level continues. The `reset` command in the Viewer starts level 1 and resets the diamond counter.

The viewer's **Start / Restart Game & Agents** button (re)starts the Docker game server (Geomates) and (re)starts the currently selected agents together. This clears the old game and agent socket connections and starts fresh agent processes, including resetting their internal model state. Use this button whenever changing players, since the game-server socket connections cannot be swapped during a game. It requires a game server container started by the Docker launcher; a manually managed server must be restarted manually. If you change your agent or level code, the restart button is sufficient to start your new agent.

## Step-by-step installation

ACT-R is required for the intended project setup and for running the included agents; human controls remain available for testing. Follow these steps to install and run it. The ACT-R sources, SBCL, and Quicklisp are needed by the agent.

### 1. Download the ACT-R 7 sources (likely already downloaded if you have completed the exercises)

Download the ACT-R 7 source code from the [official ACT-R software page](https://act-r.psy.cmu.edu/software/) and extract its source folder into the project directory, naming it `actr7.x`. The folder `actr7.x` should contain `load-act-r.lisp` and be in the same folder as `orchestrator.py`. Alternatively, you can set the `GEOMATES_ACTR_HOME` environment variable to the location of the `actr7.x` folder or adjust it directly in `orchestrator.py`. Make sure you use the ACT-R source distribution containing `load-act-r.lisp`, not just the standalone Windows application.

### 2. Install SBCL and Quicklisp (likely already installed if you have completed the exercises)

Install [Steel Bank Common Lisp (SBCL)](https://www.sbcl.org/platform-table.html) for your operating system. Open a new terminal and check that the `sbcl` command is available:

```sh
sbcl --version
```

Install [Quicklisp](https://www.quicklisp.org/) for this SBCL installation. The ACT-R source loader uses it for networking and threading dependencies. In a web browser, download the [Quicklisp installer](https://beta.quicklisp.org/quicklisp.lisp) and save it in your Downloads folder.

#### Optional: verify the installer before running it

To verify the installer, also download the [detached signature](https://beta.quicklisp.org/quicklisp.lisp.asc) and [Quicklisp release key](https://beta.quicklisp.org/release-key.txt) into the same Downloads folder. Install [GnuPG](https://gnupg.org/download/) if the `gpg` command is not available, then run:

**Windows PowerShell:**
```powershell
gpg --import "$HOME\Downloads\release-key.txt"
gpg --fingerprint release@quicklisp.org
gpg --verify "$HOME\Downloads\quicklisp.lisp.asc" "$HOME\Downloads\quicklisp.lisp"
```

**Linux/macOS:**
```sh
gpg --import "$HOME/Downloads/release-key.txt"
gpg --fingerprint release@quicklisp.org
gpg --verify "$HOME/Downloads/quicklisp.lisp.asc" "$HOME/Downloads/quicklisp.lisp"
```

Before trusting the result, check that the displayed fingerprint is exactly `D7A3 489D DEFE 32B7 D0E7 CC61 3079 65AB 028B 5FF7` (as of Nov 2026) and that verification reports a good signature. Do not run the installer if either check fails.

#### Install Quicklisp

After downloading the file (and optionally verifying it), run the installer with SBCL:

**Windows PowerShell:**
```powershell
sbcl --load "$HOME\Downloads\quicklisp.lisp" --eval "(quicklisp-quickstart:install)" --quit
```

**Linux/macOS:**
```sh
sbcl --load "$HOME/Downloads/quicklisp.lisp" --eval '(quicklisp-quickstart:install)' --quit
```

If your browser saved the file somewhere else, replace the path in the command with the location where you saved it. After installation, configure SBCL to load Quicklisp automatically whenever it starts:

**Windows PowerShell:**
```powershell
sbcl --load "$HOME\quicklisp\setup.lisp" --eval "(ql:add-to-init-file)" --quit
```

**Linux/macOS:**
```sh
sbcl --load "$HOME/quicklisp/setup.lisp" --eval '(ql:add-to-init-file)' --quit
```

The install step creates the `quicklisp` directory in your home folder; the final command adds Quicklisp to SBCL's startup configuration. You only need to do these steps once.

### 3. Install Python and Docker

Install Python 3.10 or newer and Docker Desktop (Windows/macOS) or Docker Engine (Linux). The viewer companion uses only Python's standard library; no `pip install` is needed. The gameserver (Geomates) runs in a docker container.

If the Python executable is not in your system path, please set the `GEOMATES_PYTHON` environment variable to the path of the Python executable or adjust it directly in `orchestrator.py`.


### 4. Start the game and Viewer

Start Docker before continuing. Run the guided launcher from the repository root. The `--launch` option automatically opens the viewer in your browser. **If multiple viewers are open simultaneously, connection issues with the game server may occur.**

**Windows PowerShell:**
```powershell
py -3 .\orchestrator.py --launch
```

**Linux/macOS:**
```sh
python3 orchestrator.py --launch
```

The launcher builds the `geomates:latest` Docker image if it is missing, starts the game server, and opens the Viewer at <http://127.0.0.1:8765/>. In the Viewer, select the ACT-R profile for either or both players. Every running agent terminal has **Open ACT-R debug view** and **Start ACT-R agent** buttons. For ACT-R profiles, click the first button before the second: the first sends `(run-environment)` to open the ACT-R GUI Environment; the second sends:
```lisp
(geomates-experiment)
```

When you stop the companion with Ctrl+C, it also stops a container that it started. An already-running server is left running.

An overview of the architecture is shown here:
![alt text](overview_architecture.png)
*See act-r-bfs on how to utilize Remote Procedure Call*

## Viewer, agents, and human controls

The local Python companion (`orchestrator.py`) serves the viewer, launches configured agents, and forwards human controls. It uses only the Python standard library, so no further installation is required.

The ACT-R profile uses the `actr7.x` folder in the project directory and the `sbcl` command. If the source file or SBCL is missing, the ACT-R option is shown as unavailable with a reason. Users can override the default ACT-R path by setting `GEOMATES_ACTR_HOME`.

Each agent lives in its own directory under `agents/` and may contain any number of implementation files. Its `agent.json` declares the executable and argument list; arguments and the working directory are resolved from that agent's directory, and the companion starts the configured process without invoking a shell. For example:
```json
{
  "name": "My agent",
  "command": "python",
  "args": ["agent.py", "--mode", "play"]
}
```
An agent may also declare a `sidecars` array of process objects with their own `command` and `args`. The viewer starts these alongside the main process, includes their output in the agent log, and stops them when the main process or a sidecar exits.

To add another agent, create a directory with an `agent.json` and its source files. `${ENVIRONMENT_VARIABLE}` placeholders in command and argument strings are expanded from the companion's environment. Only add profiles you trust: an agent process has the same permissions as your user.

For example, the included `agents/act-r-dummy/` profile starts an ACT-R REPL and loads the example model. To start the model, enter this in its terminal panel:
```lisp
(geomates-experiment)
``` 
Launch the profile for both players to run two independent ACT-R processes. On Unix-like systems, each agent gets a pseudo-terminal; on Windows, the built-in Python process pipes provide interactive input and output.

The server randomly assigns disc and rectangle roles; each assignment is printed in the corresponding terminal. For human play, use WASD when one player is human. When both players are human, WASD controls the disc and the arrow keys control the rectangle. Arrow keys do not control a player when only one human is selected. 

The companion listens only on `127.0.0.1`. The game server's game and viewer listeners bind to localhost when run natively. The Docker image sets `GEOMATES_BIND_ALL=1` so Docker's published ports can reach the server; only publish those ports on trusted networks.

#### Note on Remote Procedure Calls 
When ACT-R starts, it creates two files in the home directory, on Windows this is typically `C:\Users\XXXX\`, named `act-r-address.txt` and `act-r-port-num.txt`. These files contain the IP address and port number used for the RPC connection. In the viewer implementation, the main agent (or ACT-R instance) is started first. The sidecar then reads the configuration files, establishes a connection to ACT-R, and only after successful connection does it start the second agent. Since the first agent already occupies the initial port, the second agent is assigned a different port number.

## Sample Agents
The `act-r-dummy` agent is a minimal baseline example. It starts an ACT-R model, picks one of the four key presses at random, and executes that keypress. Additionally, it listens for any incoming sounds and prints them to the console.

The `act-r-bfs` agent is a more complex sample agent that focuses on navigation and communication with other programs via RPC. First, the ACT-R model listens for a server message indicating whether it is playing as the disc or the rect. However, in your agents, it is recommended that you try to determine this yourself rather than relying on a server message.
After that, a simple loop calls the remote function `python-next-step` to get the next key press for the agent.

The Python planner is implemented as follows:
1. It retrieves (`_get_visicon`) and parses (`parse_visicon`) the visicon into a collection of platforms, diamonds, and players.
2. It determines which platform the agent is standing on (`_supporting_platform`).
3. It calculates which platform transitions are reachable from each platform (`_platform_transitions`).
4. It uses BFS to calculate routes to other platforms (`_platform_routes`).
5. It picks the highest reachable diamond (`_choose_diamond`).
6. It executes an action to transfer to the platform of the chosen diamond or get closer to a diamond on the same platform (end of `plan_next_action`).

The `act-r-bfs` agent does not take the other agent into account while planning or executing actions. Furthermore, the navigation does not work for all levels/layouts. Also, I can't guarantee that there aren't any bugs in `act-r-bfs`. After all, it is only a sample agent and shouldn't be a complete solution. The agent or parts of it (e.g., parsing of the vision or the RPC connection) can be reused in your solution.

## Manually handling the game server (not recommended)

The guided launcher `orchestrator.py` builds and runs the Docker image automatically. To build the image manually, first install and start [Docker](https://www.docker.com), then run this from the repository root:
```sh
docker build -t geomates:latest .
```
Rebuild the image after changing game-server source files. When launching, the companion reuses an already-running game-server container instead of starting a duplicate.
The Dockerfile supports x86_64 and ARM64 (including Apple Silicon); it has been tested on x86_64. The game server source is included in the image. Levels are bind-mounted from `gameserver/levels.lisp` at runtime, so you can edit that file without rebuilding the image. Restart the server after changing levels; the file is read when the server starts.

### Building the game server from scratch

First install version 3.1.1 of the Box2D library. As of 2025, 2.x versions are still widely shipped with package management systems. These are incompatible with version 3.1.1 and will not work! Therefore, [download the original](https://github.com/erincatto/box2d) repository and build the library yourself. If your package manager provides version 3.1.1, you may of course use that.

Only a single dynamic library (wrapper.dll/so/dylib) needs to be built to wrap Box2D's static library. To do so, edit the Makefile to adjust the paths to the Box2D include files and static library (Box2D does not need to be installed system-wide).

**Windows using MSVC**: On Windows, use the Windows-specific Makefile provided for building the library (thanks, Jendrik!). Note that you must adapt the paths inside the Makefile!

To compile the wrapper DLL:
1. Open "Tools for Command Prompt VStudio x64" (or a similar VS Native Tools Command Prompt).
2. Navigate to the `gameserver` directory.
3. Run the following command to build the DLL using the Makefile_Windows (rename it to just Makefile):
   ```cmd
   nmake /a
   ```

## Running the game server manually 

The guided launch workflow below starts this server for you. For manual development, run the Docker image from the project root with the local level file mounted into the container.

**Linux/macOS:**
```sh
docker run --rm -p 8000:8000 -p 45678:45678 -p 8001:8001 \
  --mount type=bind,source="$(pwd)/gameserver/levels.lisp",target=/usr/src/app/gameserver/levels.lisp,readonly \
  geomates:latest
```

**Windows PowerShell:**
```powershell
docker run --rm -p 8000:8000 -p 45678:45678 -p 8001:8001 `
  --mount "type=bind,source=$((Resolve-Path .\gameserver\levels.lisp).Path),target=/usr/src/app/gameserver/levels.lisp,readonly" `
  geomates:latest
```

To run without Docker, use `sbcl --script gameserver/geomates.lisp` from the project root (after building the wrapper library).


## Author and License 
The game is distributed as open source software as is. Author is Diedrich Wolter, address all requests to him.
The sample agents are written by Timon Dohnke. 

 Geomates uses two Lisp packages provided under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) for open source software: [base64](https://github.com/massung/base64) and [sha1](https://github.com/massung/sha1).
