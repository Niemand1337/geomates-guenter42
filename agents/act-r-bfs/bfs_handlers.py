"""ACT-R bridge with a small platform-graph navigation example."""

from collections import deque
from dataclasses import dataclass
import math
import re


_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
_LOCATION_RE = re.compile(
    rf"\(\s*({_NUMBER})\s+({_NUMBER})(?:\s+{_NUMBER})?\s*\)"
)
_NUMBER_RE = re.compile(_NUMBER)

_DISC_JUMP_HEIGHT = 8.0
_DISC_JUMP_RANGE = 8.0
_DISC_COLLECTION_DISTANCE = 2.0
_RECT_MAX_RATIO = 8.0
_RECT_MAX_HEIGHT = 20.0
_POSITION_TOLERANCE = 0.5


@dataclass(frozen=True)
class SceneObject:
    value: str
    x: float
    y: float
    width: float | None = None
    height: float | None = None
    radius: float | None = None


@dataclass
class VisiconScene:
    players: dict[str, SceneObject]
    platforms: list[SceneObject]
    diamonds: list[SceneObject]


def _column_starts(header):
    return {
        match.group().lower(): match.start()
        for match in re.finditer(r"\S+", header)
    }


def _parse_float(value):
    match = _NUMBER_RE.search(value)
    return float(match.group()) if match else None


'''Parses the ACT-R printed-visicon table into useful scene objects'''
def parse_visicon(text: str) -> VisiconScene:
    """Parse the ACT-R printed-visicon table into useful scene objects."""
    scene = VisiconScene(players={}, platforms=[], diamonds=[])
    columns = None
    for line in text.splitlines():
        if columns is None:
            candidate = _column_starts(line)
            if {"name", "loc", "value"}.issubset(candidate):
                columns = candidate
            continue

        ordered_columns = sorted(
            ((start, name) for name, start in columns.items()),
            key=lambda column: column[0],
        )
        row = {}
        for index, (start, name) in enumerate(ordered_columns):
            end = (
                ordered_columns[index + 1][0]
                if index + 1 < len(ordered_columns)
                else None
            )
            row[name] = line[start:end].strip()
        location = _LOCATION_RE.search(row.get("loc", ""))
        value = row.get("value", "").strip().strip('"').lower()
        if not location or value not in {"disc", "rect", "platform", "diamond"}:
            continue

        item = SceneObject(
            value=value,
            x=float(location.group(1)),
            y=float(location.group(2)),
            width=_parse_float(row.get("width", "")),
            height=_parse_float(row.get("height", "")),
            radius=_parse_float(row.get("radius", "")),
        )
        if value in {"disc", "rect"}:
            scene.players[value] = item
        elif value == "platform":
            scene.platforms.append(item)
        else:
            scene.diamonds.append(item)
    return scene


def _player_half_size(player_type, player):
    if player_type == "disc":
        radius = player.radius
        return radius, radius
    return player.width/ 2.0, player.height/ 2.0


def _platform_top(platform):
    if platform.height is None:
        return None
    return platform.y + platform.height / 2.0


def _standing_interval(platform, half_width):
    if platform.width is None or platform.width <= 0:
        return None
    return (
        platform.x - platform.width / 2.0 - half_width,
        platform.x + platform.width / 2.0 + half_width,
    )


def _supporting_platform(scene, player_type, player):
    half_width, half_height = _player_half_size(player_type, player)
    player_bottom_y = player.y - half_height
    candidates = []
    for index, platform in enumerate(scene.platforms):
        top = _platform_top(platform)
        interval = _standing_interval(platform, half_width)
        if top is None or interval is None:
            continue
        if interval[0] <= player.x <= interval[1]:
            gap = abs(player_bottom_y - top)
            if gap <= 1.5:
                candidates.append((gap, index))
    return min(candidates)[1] if candidates else None


def _platform_transitions(scene, player_type, player):
    """Connect platforms that the player can approximately move between."""
    half_width, _ = _player_half_size(player_type, player)
    platform_data = []
    for index, platform in enumerate(scene.platforms):
        # Skip walls and top border on the screen
        if platform.height > 3 * platform.width or platform.y >= 39:
            continue
        
        interval = _standing_interval(platform, half_width)
        top = _platform_top(platform)
        if interval is not None and top is not None:
            platform_data.append((index, interval, top))

    transitions = {index: [] for index, _, _ in platform_data}

    # Test from which platforms the player can jump or move to other platforms
    for source_index, source_interval, source_top in platform_data:
        for target_index, target_interval, target_top in platform_data:
            if source_index == target_index:
                continue

            # Check if the player can jump between the two platforms
            height_difference = target_top - source_top
            if player_type == "disc":
                if height_difference > _DISC_JUMP_HEIGHT:
                    continue
                max_gap = _DISC_JUMP_RANGE
            else:
                if height_difference > _POSITION_TOLERANCE:
                    continue
                max_gap = max(1.0, half_width) #Could be increased with clever reshaping

            
            overlap_left = max(source_interval[0], target_interval[0])
            overlap_right = min(source_interval[1], target_interval[1])

            if overlap_left <= overlap_right:
                #Platforms with overlap
                higher_platform_interval = target_interval if target_top > source_top else source_interval 
                boottom_platform_interval = target_interval if target_top <= source_top else source_interval
                bottom_platform_centre = (boottom_platform_interval[0] + boottom_platform_interval[1]) / 2.0
                launch_x = higher_platform_interval[0] if abs(higher_platform_interval[0] - bottom_platform_centre) < abs(higher_platform_interval[1] - bottom_platform_centre) else higher_platform_interval[1]
                gap = 0.0
            elif source_interval[1] < target_interval[0]:
                launch_x, landing_x = source_interval[1], target_interval[0]
                gap = landing_x - launch_x
            else:
                launch_x, landing_x = source_interval[0], target_interval[1]
                gap = launch_x - landing_x

            # Check if the gap is too large for the player to jump or move across
            if gap > max_gap:
                continue

            needs_jump = player_type == "disc" and (
                gap > _POSITION_TOLERANCE
                or height_difference > _POSITION_TOLERANCE
            )
            transitions[source_index].append(
                (target_index, launch_x, needs_jump)
            )
    return transitions, dict((index, (interval, top)) for index, interval, top in platform_data)


def _platform_routes(transitions, start):
    """Breadth-first search for the fewest platform changes."""
    distance = {start: 0}
    first_transition = {}
    queue = deque([start])
    while queue:
        platform = queue.popleft()
        for transition in transitions.get(platform, ()):
            target = transition[0]
            if target in distance:
                continue
            distance[target] = distance[platform] + 1
            first_transition[target] = (
                transition if platform == start
                else first_transition[platform]
            )
            queue.append(target)
    return distance, first_transition


def _choose_diamond(scene, player_type, player, routes, platform_data, half_height):
    """Choose the highest collectible diamond and a reachable platform for it."""
    reachable_platforms = [
        (platform, interval, top)
        for platform, (interval, top) in platform_data.items()
        if platform in routes
    ]
    best_choice = None

    for diamond in scene.diamonds:
        platform_options = []
        # Check if diamond is reachable from a platform
        for platform, interval, top in reachable_platforms:
            stand_x = min(max(diamond.x, interval[0]), interval[1])
            player_y = top + half_height
            dx, dy = diamond.x - stand_x, diamond.y - player_y
            distance_to_platform = math.hypot(dx, dy)

            if player_type == "disc":
                if distance_to_platform <= _DISC_COLLECTION_DISTANCE:
                    final_action = "none"
                elif (
                    0 < dy <= _DISC_JUMP_HEIGHT
                    and abs(dx) <= _DISC_JUMP_RANGE
                ):
                    final_action = "move-up"
                else:
                    continue
            else:
                required_height = diamond.y - top
                if (
                    not player.height
                    or not player.width
                    or required_height < 0
                    or required_height > _RECT_MAX_HEIGHT
                ):
                    continue
                half_width, half_height = player.width / 2.0, player.height / 2.0
                half_area = half_width * half_height
                if half_area <= 0:
                    continue

                minimum_ratio = max(
                    1.0 / _RECT_MAX_RATIO,
                    dx * dx / half_area,
                )
                maximum_ratio = min(
                    _RECT_MAX_RATIO,
                    half_area / (dy * dy) if dy else _RECT_MAX_RATIO,
                )
                current_ratio = player.width / player.height
                if minimum_ratio > maximum_ratio or current_ratio < minimum_ratio:
                    continue
                final_action = (
                    "move-up" if current_ratio > maximum_ratio else "none"
                )

            platform_options.append(
                (
                    distance_to_platform,
                    routes[platform],
                    platform,
                    stand_x,
                    final_action,
                )
            )

        if not platform_options:
            continue

        # Use the closest reachable standing position for this diamond.
        _, route_length, platform, stand_x, final_action = min(
            platform_options
        )
        if best_choice is None or diamond.y > best_choice[0]:
            best_choice = (
                diamond.y,
                route_length,
                platform,
                stand_x,
                diamond.x,
                final_action,
            )

    if best_choice is None:
        return None
    _, route_length, platform, stand_x, diamond_x, final_action = best_choice
    return route_length, platform, stand_x, diamond_x, final_action


def _horizontal_action(player_type, current_x, target_x, predicted_displacement):
    if player_type != "disc":
        difference = target_x - current_x
        if abs(difference) <= _POSITION_TOLERANCE:
            return "none"
        return "move-right" if difference > 0 else "move-left"

    predicted_x = current_x + predicted_displacement
    difference = target_x - predicted_x
    if abs(difference) <= _POSITION_TOLERANCE:
        return "none"
    return "move-right" if difference > 0 else "move-left"


def plan_next_action(
    scene: VisiconScene, player_type: str, predicted_displacement=0.0
):
    """Plan a route using BFS over platforms, then return one movement intention."""
    if player_type not in {"disc", "rect"}:
        return "none"
    player = scene.players.get(player_type)
    if player is None or not scene.diamonds:
        return "none"

    start = _supporting_platform(scene, player_type, player)
    if start is None:
        return "none"
    
    transitions, platform_data = _platform_transitions(
        scene, player_type, player
    )
    # Routes is a dict mapping platform index to the number of transitions to reach it from the start platform
    # First_transitions is a dict mapping platform index to the first transition to take from the start platform to reach it
    routes, first_transitions = _platform_routes(transitions, start)
    _, half_height = _player_half_size(player_type, player)
    goal = _choose_diamond(
        scene, player_type, player, routes, platform_data, half_height
    )
    if goal is None:
        return "none"

    route_length, target_platform, target_x, diamond_x, final_action = goal
    predicted_distance = abs(predicted_displacement)
   
    if route_length:
        _, launch_x, needs_jump = first_transitions[
            target_platform
        ]
        if (
            needs_jump
            and abs(player.x - launch_x) <= 3 * predicted_distance # Early jump to avoid overshooting the launch point
            and (launch_x - player.x) * predicted_displacement > 0  # Check moving right dirction
        ):  
            return "move-up"
        action = _horizontal_action(
            player_type, player.x, launch_x, predicted_displacement
        )
        if action != "none":
            return action
        return "move-up" if needs_jump else "none"

    if player_type == "rect" and final_action == "move-up":
        if abs(player.x - diamond_x) <= player.width / 2.0:
            return "move-up"

    if (
        final_action == "move-up"
        and abs(player.x - target_x) <= 3 * predicted_distance
        and (target_x - player.x) * predicted_displacement > 0
    ):
        return "move-up"
    
    action = _horizontal_action(
        player_type, player.x, target_x, predicted_displacement
    )
    if action != "none":
        return action
    
    return final_action


class BFSBridge:
    def __init__(self, actr_eval):
        self.actr_eval = actr_eval
        self.latest_visicon = None
        self.player_type = None
        self.previous_x = None

    @staticmethod
    def _player_type(args):
        value = args[0] if args else None
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if value is None:
            return None

        player_type = str(value).strip().strip("'\"").lower()
        if player_type in ("", "nil", "none"):
            return None
        if player_type not in ("disc", "rect"):
            raise ValueError("player type must be 'disc', 'rect', or nil")
        return player_type

    def _get_visicon(self, model):
        response = self.actr_eval("printed-visicon", model)
        if not isinstance(response, dict):
            raise RuntimeError("ACT-R returned an invalid printed-visicon response")
        if response.get("error") is not None:
            raise RuntimeError(f"ACT-R printed-visicon failed: {response['error']}")

        result = response.get("result")
        if isinstance(result, (list, tuple)):
            if not result:
                raise RuntimeError("ACT-R returned an empty printed-visicon result")
            visicon = result[0]
        else:
            visicon = result
        if not isinstance(visicon, str):
            raise RuntimeError("ACT-R printed-visicon did not return text")
        return visicon

    def cmd_print_vis(self, args, model):
        self.latest_visicon = self._get_visicon(model)

    def cmd_next_step(self, args, model):
        player_type = self._player_type(args)
        if player_type != self.player_type:
            self.previous_x = None
        self.player_type = player_type
        self.latest_visicon = self._get_visicon(model)
        scene = parse_visicon(self.latest_visicon)
        player = scene.players.get(self.player_type)
        if player is None:
            self.previous_x = None
            predicted_displacement = 0.0
        else:
            predicted_displacement = (
                player.x - self.previous_x if self.previous_x is not None else 0.0
            )
            self.previous_x = player.x
        action = plan_next_action(
            scene,
            self.player_type,
            predicted_displacement=predicted_displacement,
        )
        return action

    def handlers(self):
        return {
            "print_vis": self.cmd_print_vis,
            "next_step": self.cmd_next_step,
        }

    def register_with_actr(self, sock, send_json):
        send_json(sock, {
            "method": "add",
            "params": [
                "python-print-visible",
                "print_vis",
                "Print ACT-R visicon",
            ],
            "id": None,
        })
        send_json(sock, {
            "method": "add",
            "params": [
                "python-next-step",
                "next_step",
                "Get the next movement from the Python platform planner",
            ],
            "id": None,
        })


def setup(sock, send_json, actr_eval):
    bridge = BFSBridge(actr_eval)
    bridge.register_with_actr(sock, send_json)
    return bridge.handlers()
