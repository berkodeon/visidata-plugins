"""Manage VisiData plugins with vdpm, from inside VisiData.

Takes over ``System > Plugins Sheet``.  The built-in sheet behind that menu
entry only lists plugins installed as pip entry points, so it stays empty for
anything vdpm put in ``~/.visidata/plugins``.  This hands the terminal to
``vdpm interactive`` instead, and picks VisiData back up when it exits.

Requires the vdpm binary on PATH, or the vdpm_cmd option pointed at it.
"""

import os
import os.path
import shutil
import subprocess

from visidata import BaseSheet, SuspendCurses, VisiData, vd

vd.option("vdpm_cmd", "vdpm", "command to run vdpm", replay=True)

NESTED_ENV = "VDPM_INTERACTIVE"


@VisiData.api
def openVdpm(vd):
    """Hand the terminal to `vdpm interactive` until it exits.

    vdpm runs a VisiData session of its own, which loads this plugin as well, so
    the child is tagged with an environment variable to stop it from launching
    another vdpm from inside the first one.

    Enabling or disabling a plugin rewrites .visidatarc, but an already-running
    VisiData cannot unload a module that has registered commands and options, so
    the changes land on the next start rather than this one.
    """
    if os.environ.get(NESTED_ENV):
        vd.fail("already inside a vdpm session")

    exe = os.path.expanduser(vd.options.vdpm_cmd)
    if not (shutil.which(exe) or os.path.isfile(exe)):
        vd.fail(f"vdpm not found: {exe}  (set the vdpm_cmd option)")

    with SuspendCurses():
        returncode = subprocess.run(
            [exe, "interactive"], env={**os.environ, NESTED_ENV: "1"}
        ).returncode

    if returncode != 0:
        vd.warning(f"vdpm exited with status {returncode}")
    else:
        vd.status("plugin changes take effect when VisiData restarts")


BaseSheet.addCommand(
    None, "open-plugins", "vd.openVdpm()", "manage plugins with vdpm"
)

vd.addMenuItems(
    """
    System > Plugins Sheet > open-plugins
"""
)
