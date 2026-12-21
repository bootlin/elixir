FROM debian:forky AS base

RUN \
  apt-get update && \
  apt-get --no-install-recommends -y install \
    python3 \
    python3-jinja2 \
    python3-pygments \
    python3-falcon \
    python3-bsddb3 \
    libdb5.3t64 \
    git \
    ca-certificates \
    apache2 \
    libapache2-mod-wsgi-py3 \
    universal-ctags \
    wget

WORKDIR /usr/local/elixir/

RUN mkdir -p /srv/elixir-data/

COPY ./docker/000-default.conf /etc/apache2/sites-available/000-default.conf
COPY ./docker/gitconfig /etc/gitconfig

RUN a2enmod rewrite

EXPOSE 80

ARG ELIXIR_VERSION

ENV ELIXIR_VERSION=$ELIXIR_VERSION \
    LXR_PROJ_DIR=/srv/elixir-data \
    ELIXIR_ROOT=/srv/elixir-data \
    PATH="/usr/local/elixir/utils:$PATH" \
    PYTHONUNBUFFERED=1

COPY . /usr/local/elixir/

FROM base AS test

RUN apt-get update && apt-get --no-install-recommends -y install python3-pytest

# Without a version, git complains on stderr, which fails the web tests
ENV ELIXIR_VERSION=test

ENTRYPOINT ["pytest"]

FROM base

ENTRYPOINT ["/usr/sbin/apache2ctl", "-D", "FOREGROUND"]
