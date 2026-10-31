# The Nginx image: official Nginx + our configuration + a copy of the static files.
# Build context is the repository root (docker-compose.prod.yml), because the static files come from app/static.
#
# 1.30 is Nginx's STABLE branch (even minor numbers; odd ones are mainline).
# The tag follows the newest 1.30.x patch release on each rebuild.
# The `http2 on;` directive in conf.d/site.conf needs 1.25.1 or newer.
# I could not pull this image in the environment where the file was written (no Docker daemon, Docker Hub unreachable), so the tag is unverified:
# if the build says it does not exist, use the newest `*-alpine` stable tag from Docker Hub.
FROM nginx:1.30-alpine

# The image ships a default site on port 80 that would answer next to ours.
RUN rm -f /etc/nginx/conf.d/default.conf

COPY docker/nginx/nginx.conf /etc/nginx/nginx.conf
COPY docker/nginx/conf.d/ /etc/nginx/conf.d/
COPY docker/nginx/snippets/ /etc/nginx/snippets/
COPY docker/nginx/errors/ /etc/nginx/errors/

# The font licences (OFL-*.txt) sit next to the fonts and travel with them, as the licence requires.
COPY app/static /srv/static
# A Windows checkout can give files odd permissions; Nginx's workers only need to read.
RUN chmod -R a+rX /srv/static /etc/nginx/errors
