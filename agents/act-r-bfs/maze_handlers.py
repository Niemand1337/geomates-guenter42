import math, heapq, random
import numpy as np
from pyparsing import Word, nums, Suppress, LineEnd, SkipTo, ParserElement

# PART 1: PARSER FOR VISICON OUTPUT.
# (This is a bit oversimplified, since we are only considering the visicon as a sort of sensor)
# Would recomend to simply print the visicon to the console first and checking it for yourself with "print-visicon"


ParserElement.set_default_whitespace_chars(" \t")

INT = Word(nums + "-").set_parse_action(lambda t: int(t[0]))
LP, RP = map(Suppress, "()")

KINDS = {"TEXT", "OVAL", "BOX", "LINE", "IMAGE", "CURSOR"}
COLORS = { "BLACK","RED","BLUE","GREEN","YELLOW"}

row_expr = (
    SkipTo(LP)("pre")
    + LP + INT("x") + INT("y") + INT("z") + RP
    + SkipTo(LineEnd())("tail")
)

def parse_visicon_with_grammar(text: str):
    rows = []
    for tokens, _, _ in row_expr.scan_string(text):
        tail = tokens["tail"].upper()
        rows.append({
            "x": tokens["x"],
            "y": tokens["y"],
            "z": tokens["z"],
            "kind":  next((k for k in KINDS  if k in tail), "?"),
            "color": next((c for c in COLORS if c in tail), "?"),
        })
    return rows

## PART 2: ACTUALLY SEARCHING

def informed_search(start, goal, maze):
    H, W = maze.shape
    manhattan = lambda x,y: abs(goal[0]-x) + abs(goal[1]-y)
    step      = lambda a,b: 1.0 if (a[0]==b[0] or a[1]==b[1]) else math.sqrt(2.0)
    nbrs      = lambda x,y: [(x-1,y),(x+1,y),(x,y-1),(x,y+1)]

    pq = [(manhattan(*start), 0.0, start[0], start[1], [start])]
    best = {(start[0], start[1]): 0.0}
    closed = set()

    while pq:
        f, g, x, y, path = heapq.heappop(pq)
        if (x,y) in closed:
            continue
        if (x,y) == goal:
            return path
        closed.add((x,y))

        for nx, ny in nbrs(x,y):
            if not (0 <= nx < H and 0 <= ny < W):
                continue
            if maze[nx, ny] != 0 or (nx,ny) in closed:
                continue
            ng = g + step((x,y),(nx,ny))
            if ng < best.get((nx,ny), float("inf")):
                best[(nx,ny)] = ng
                heapq.heappush(pq, (ng + manhattan(nx,ny), ng, nx, ny, path + [(nx,ny)]))

    return None


class MazeModule:
    def __init__(self, actr_eval, maze_shape=(9,49),
                 offset=25, tile_size=25, start_pos=(12,12)):
        self.actr_eval = actr_eval
        self.maze = np.zeros(maze_shape, dtype=int)
        self.offset = offset
        self.tile_size = tile_size
        self.start_x, self.start_y = start_pos

    def pixels_to_pos(self, p):
        x = ((p[0] - self.offset) // self.tile_size) - self.start_x
        y = ((p[1] - self.offset) // self.tile_size) - self.start_y
        return int(x), int(y)

    def build_maze_layout_from_rows(self, rows):
        H, W = self.maze.shape
        grid = np.zeros((H, W), dtype=int)
        for r in rows:
            if r["kind"] == "OVAL" and r["color"] == "BLUE":
                gx, gy = self.pixels_to_pos((r["x"], r["y"]))
                if 0 <= gy < H and 0 <= gx < W:
                    grid[gy, gx] = 1
        return grid

    def _norm4(self, args):
        a = args[0] if args and isinstance(args[0], (list,tuple)) else args
        sx_px, sy_px, gx_px, gy_px = (int(float(v)) for v in a[:4])
        return sx_px, sy_px, gx_px, gy_px

    # COMMANDS!

    def cmd_print_vis(self, args, model):
        v = self.actr_eval("printed-visicon", model)  # Fun-Fact: we can call actr commands from here as well!
        vis = (v.get("result") or [""])[0]
        rows = parse_visicon_with_grammar(vis)
        self.maze[:] = np.maximum(self.maze, self.build_maze_layout_from_rows(rows))
        print(self.maze)
        return None

    def cmd_next_step(self, args, model):
        print("cmd_next_step:", args)
        try:
            sx_px, sy_px, gx_px, gy_px = self._norm4(args)
            sx, sy = self.pixels_to_pos((sx_px, sy_px))
            gx, gy = self.pixels_to_pos((gx_px, gy_px))
            start, goal = (sy, sx), (gy, gx)
            path = informed_search(start, goal, self.maze)
            print("path:", path)
            if not path or len(path) < 2:
                print("No path or already at goal.")
                return random.choice(["left","right","up","down"])
            ny, nx = path[1]
            dx, dy = nx - start[1], ny - start[0]
            if dx == 1:  return "right"
            if dx == -1: return "left"
            if dy == 1:  return "down"
            if dy == -1: return "up"
            print("Next step is same as current?")
            return random.choice(["left","right","up","down"])
        except Exception as e:
            print("Error in cmd_next_step:", e)
            return random.choice(["left","right","up","down"])

    # ---- helpers for integration ----

    def handlers(self): # HERE: you need to update this housekeeping methods if you add something!
        return {
            "print_vis": self.cmd_print_vis,
            "next_step": self.cmd_next_step,
        }

    def register_with_actr(self, sock, send_json):
        add = lambda pub, priv, doc: send_json(sock, {
            "method":"add",
            "params":[pub, priv, doc],
            "id":None
        })
        add("python-print-visible","print_vis","Print ACT-R visicon")
        add("python-next-step",    "next_step","Get next step towards goal")

# --- setup entry point ---

def setup(sock, send_json, actr_eval, **maze_kwargs):
    """
    Create MazeModule, register commands with ACT-R, and return handler dict.
    """
    maze = MazeModule(actr_eval, **maze_kwargs)
    maze.register_with_actr(sock, send_json)
    return maze.handlers()
