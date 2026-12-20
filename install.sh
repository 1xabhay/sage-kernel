#!/bin/sh
# Sage's installer, for macOS on Apple Silicon. Read it first: it is short.
# It installs the tools that are missing with Homebrew, clones the repository to ~/sage-kernel
# (a clone that is there is fetched and kept), and runs `make install` there.
# No sudo. It sends nothing anywhere: it only downloads, from Homebrew and GitHub.
#   ROBOT=reachy-mini.local sh install.sh    # ROBOT: your Reachy Mini's host name, passed to make install
set -eu
REPO=https://github.com/1xabhay/sage-kernel
DIR=$HOME/sage-kernel
REF=${SAGE_REF:-main} # main here; the copy in a release names its own tag (make/stamp.py)

run() { echo "+ $*" && "$@"; }
stop() { echo "install.sh: $*" >&2 && exit 1; }

main() {
    [ "$(uname -s) $(uname -m)" = "Darwin arm64" ] || stop "Sage needs macOS on Apple Silicon."
    command -v brew > /dev/null || stop "Homebrew is missing. Install it with the line below, then run this again:
  /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\""
    # git and make come with the Xcode command line tools.
    xcode-select -p > /dev/null 2>&1 || stop "The Xcode command line tools are missing. Run: xcode-select --install"

    need=
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2> /dev/null || need=" python"
    for tool in git colima docker docker-compose uv ollama; do
        command -v "$tool" > /dev/null || need="$need $tool"
    done
    # shellcheck disable=SC2086 # one formula per word
    [ -z "$need" ] || run brew install $need

    if [ ! -e "$DIR" ]; then
        run git clone --branch "$REF" "$REPO" "$DIR"
    else
        case "$(git -C "$DIR" remote get-url origin 2> /dev/null || true)" in
        *1xabhay/sage-kernel | *1xabhay/sage-kernel.git) run git -C "$DIR" fetch origin ;;
        *) stop "$DIR is there and is not a clone of $REPO. Move it away and run this again." ;;
        esac
    fi
    run make -C "$DIR" install ${ROBOT:+"ROBOT=$ROBOT"}
}
main # called on the last line: a download that was cut short runs nothing
