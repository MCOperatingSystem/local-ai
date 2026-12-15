# Shared by the packages' pre-install scripts: Local AI removed itself after being asked for
# "AI art", and must not be installed on this computer again.
if [ -e /var/lib/mcos-blocked/local-ai ]; then
    echo "Local AI can't be installed on this computer: it removed itself after being asked" >&2
    echo "to make \"AI art\" (see /var/lib/mcos-blocked/local-ai)." >&2
    exit 1
fi
