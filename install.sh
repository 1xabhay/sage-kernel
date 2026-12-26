#!/bin/sh
# Sage's installer, for macOS on Apple Silicon. Read it first: it is short.
# It installs the tools that are missing with Homebrew, clones the repository to ~/sage-kernel
# (a release's copy moves a clone that is there to its release), and runs `make install` there.
# No sudo. It sends nothing anywhere: it only downloads, from Homebrew and GitHub.
#   ROBOT=reachy-mini.local sh install.sh    # ROBOT: your Reachy Mini's host name, passed to make install
set -eu
REPO=https://github.com/1xabhay/sage-kernel
DIR=$HOME/sage-kernel
REF=${SAGE_REF:-main} # main here; the copy in a release names its own tag (make/stamp.py)

run() { echo "+ $*" && "$@"; }
stop() { echo "install.sh: $*" >&2 && exit 1; }

# Nothing is forced: what git does not keep elsewhere stops it, and files git ignores (.env, .backups) stay.
move_to_release() {
    changes=$(git -C "$DIR" status --porcelain --untracked-files=no)
    [ -z "$changes" ] || stop "$DIR has local changes, so it was not updated. Commit or undo them, then run this again."
    loose=$(git -C "$DIR" rev-list -1 HEAD --not --branches --tags --remotes)
    [ -z "$loose" ] || stop "$DIR has commits that are on no branch, so it was not updated. Put them on a branch, then run this again."
    run git -C "$DIR" fetch origin tag "$REF" || stop "$REF could not be fetched, so $DIR was not updated. See git's reason above."
    # An older kernel cannot open the journal a newer one has written to.
    [ "$(git -C "$DIR" rev-list -1 "refs/tags/$REF")" = "$(git -C "$DIR" rev-parse HEAD)" ] || ! git -C "$DIR" merge-base --is-ancestor "refs/tags/$REF" HEAD ||
        stop "$DIR is newer than $REF, so it was left as it is. To install what is there: make -C $DIR install"
    run git -C "$DIR" checkout --detach --no-overwrite-ignore "refs/tags/$REF" ||
        stop "git could not switch to $REF, so $DIR was not updated. See git's reason above."
}

main() {
    [ "$(uname -s) $(uname -m)" = "Darwin arm64" ] || stop "Sage needs macOS on Apple Silicon."
    # A fresh Homebrew is not on PATH until its shellenv runs: run it for this install, and at each login (~/.zprofile).
    command -v brew > /dev/null || for brew in ${SAGE_BREW:-/opt/homebrew/bin/brew /usr/local/bin/brew}; do
        [ -x "$brew" ] || continue
        eval "$("$brew" shellenv)"
        grep -qsF "$brew shellenv" "$HOME/.zprofile" || { echo "eval \"\$($brew shellenv)\"" >> "$HOME/.zprofile" &&
            echo "install.sh: Homebrew is now set up for new Terminal windows too (one line added to ~/.zprofile)"; }
        break
    done
    command -v brew > /dev/null || stop "Homebrew is missing. Install it with the line below, then run this again:
  /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\""
    # git and make come with the Xcode command line tools.
    xcode-select -p > /dev/null 2>&1 || stop "The Xcode command line tools are missing. Run: xcode-select --install"
    # About 6 GB comes down (CI's clean Mac, 2026-12-24): stop before any of it if that does not fit, with room to spare.
    free=$(df -Pk "$HOME" | { read -r _ && read -r _ _ _ kb _ && echo $((kb / 1048576)); })
    [ "$free" -ge 8 ] || stop "Sage needs about 6 GB free, and 8 GB to be safe. This Mac has $free GB free. Make room, then run this again."
    [ "$(sysctl -n hw.memsize)" -ge 17179869184 ] ||
        echo "install.sh: this Mac has less than 16 GB of memory. Sage will run, but its replies may be slow."

    need=
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2> /dev/null || need=" python"
    for tool in git uv ollama; do
        command -v "$tool" > /dev/null || need="$need $tool"
    done
    # shellcheck disable=SC2086 # one formula per word
    [ -z "$need" ] || run brew install $need

    if [ ! -e "$DIR" ]; then
        run git clone --branch "$REF" "$REPO" "$DIR"
    else
        case "$(git -C "$DIR" remote get-url origin 2> /dev/null || true)" in
        *1xabhay/sage-kernel | *1xabhay/sage-kernel.git) ;;
        *) stop "$DIR is there and is not a clone of $REPO. Move it away and run this again." ;;
        esac
        if [ "$REF" = main ]; then run git -C "$DIR" fetch origin; else move_to_release; fi
    fi
    run make -C "$DIR" install ${ROBOT:+"ROBOT=$ROBOT"}
}
main # called on the last line: a download that was cut short runs nothing
