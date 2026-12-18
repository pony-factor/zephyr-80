"""Exercise pinned darknao rendering with the real keymap and both board LED lookups."""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from test_rgb_patches import function

def main():
    app = Path(sys.argv[1]) / "app"
    repo = Path(__file__).resolve().parents[1]
    source = (app / "src/rgb_underglow.c").read_text()
    def driver(name):
        signature = re.search(r"static [^;{]+?\b" + name + r"\([^;{]+\)(?= \{)", source).group()
        return function(source, signature)
    keymap = (repo / "config/community-rgb/glove80.keymap").read_text()
    assert "&rgb_ug RGB_EFS_CMD 4" in keymap.split("magic_layer {", 1)[1].split("factory_test_layer", 1)[0]
    assert "CONFIG_ZMK_RGB_UNDERGLOW_ON_START=n" in (repo / "config/community-rgb/glove80.conf").read_text()
    colors = re.findall(r"&ug (0x[0-9A-Fa-f]{6})", keymap)
    expected = {
        **dict.fromkeys(range(10), "0x0070FF"),
        **dict.fromkeys(range(35, 40), "0x00A080"),
        **dict.fromkeys(range(40, 45), "0xA045F0"),
        **dict.fromkeys(range(69, 75), "0xD07010"),
    }
    assert colors == [expected.get(key, "0x000000") for key in range(80)]
    lookups = []
    with tempfile.TemporaryDirectory(prefix="glove80-per-key-") as tmp:
        for half in ("lh", "rh"):
            board = (app / f"boards/arm/glove80/glove80_{half}.dts").read_text()
            lookup = re.findall(r"<(\d+)>", board.split("pixel-lookup =", 1)[1].split(";", 1)[0])
            assert len(lookup) == 40
            lookups.extend(map(int, lookup))
            test = f"""
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#define STRIP_NUM_PIXELS 40
#define ZMK_KEYMAP_LEN 80
#define LOG_DBG(...) ((void)0)
static const uint8_t lookup[40] = {{ {", ".join(lookup)} }};
static uint8_t rgb_pixel_lookup(int pixel) {{ return lookup[pixel]; }}
static int k_uptime_get(void) {{ return 0; }}
struct zmk_behavior_binding {{ int behavior_dev; int color; }};
struct zmk_behavior_binding_event {{ int position, layer, timestamp; }};
struct led_rgb {{ uint8_t r, g, b; }};
struct zmk_led_hsb {{ uint8_t b; }};
static struct {{ struct zmk_led_hsb color; }} state = {{ {{ 255 }} }};
static struct led_rgb pixels[40];
static int binding_pressed(struct zmk_behavior_binding *binding, struct zmk_behavior_binding_event event) {{
    assert(event.position < ZMK_KEYMAP_LEN && event.layer == 0);
    return binding->color;
}}
struct behavior_driver_api {{
    int (*binding_pressed)(struct zmk_behavior_binding *, struct zmk_behavior_binding_event);
}};
static const struct behavior_driver_api behavior = {{binding_pressed}};
struct device {{ const void *api; }};
static const struct device dev = {{ &behavior }};
static const struct device *zmk_behavior_get_binding(int ignore) {{ return &dev; }}
{driver("hex_to_rgb")}
{driver("zmk_rgb_underglow_apply_rgbmap")}
int main(void) {{
    const struct zmk_behavior_binding map[] = {{ {", ".join("{0, " + c + "}" for c in colors)} }};
    assert(zmk_rgb_underglow_apply_rgbmap(map, ZMK_KEYMAP_LEN, 0));
    int blue = 0, home = 0, amber = 0, dark = 0;
    for (int pixel = 0; pixel < STRIP_NUM_PIXELS; pixel++) {{
        int color = pixels[pixel].r << 16 | pixels[pixel].g << 8 | pixels[pixel].b;
        assert(color == map[lookup[pixel]].color);
        blue += color == 0x0070FF;
        home += color == {"0x00A080" if half == "lh" else "0xA045F0"};
        amber += color == 0xD07010;
        dark += color == 0;
    }}
    assert(blue == 5 && home == 5 && amber == 3 && dark == 27);
}}
"""
            path = Path(tmp) / "map.c"
            binary = Path(tmp) / "map"
            path.write_text(test)
            subprocess.run(["cc", "-std=c11", str(path), "-o", str(binary)], check=True)
            subprocess.run([str(binary)], check=True)
    assert sorted(lookups) == list(range(80))
    print("Community RGB: both real board LED lookups render the four-group palette")

if __name__ == "__main__":
    main()
