# start-cosmic sources the login profile. Do not assume /usr/local is a
# symlink to /var/usrlocal: the image ships the greetd wrappers in /usr/local.
case ":${XDG_DATA_DIRS:-}:" in
    *:/var/usrlocal/share:*) ;;
    *) export XDG_DATA_DIRS="/var/usrlocal/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}" ;;
esac
