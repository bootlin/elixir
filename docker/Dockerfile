FROM debian:forky AS ctags

RUN \
  apt-get update && \
  apt-get --no-install-recommends -y install \
    autoconf \
    automake \
    build-essential \
    ca-certificates \
    git \
    pkg-config

WORKDIR /build/

COPY docker/ctags-final-keyword.patch ./

RUN \
  git -c advice.detachedHead=false clone --branch v6.2.1 --depth 1 \
    https://github.com/universal-ctags/ctags.git && \
  cd ctags && \
  git apply ../ctags-final-keyword.patch && \
  ./autogen.sh && \
  ./configure && \
  make -j $(nproc) ctags

FROM debian:forky AS base

RUN \
  apt-get update && \
  apt-get --no-install-recommends -y install \
    python3 \
    git \
    ca-certificates \
    apache2 \
    libapache2-mod-wsgi-py3 \
    wget

COPY --from=ctags /build/ctags/ctags /usr/local/bin/

COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /uvx /usr/local/bin/

ENV UV_PYTHON_DOWNLOADS=never

WORKDIR /usr/local/elixir/

# The dependencies only, kept in the cache when the code changes
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache \
    --compile-bytecode

RUN mkdir -p /srv/elixir-data/

COPY ./docker/000-default.conf /etc/apache2/sites-available/000-default.conf
COPY ./docker/gitconfig /etc/gitconfig

RUN a2enmod rewrite

# Installed in editable mode: templates/ and static/ are next to elixir/
COPY . /usr/local/elixir/
RUN uv sync --frozen --no-dev --no-cache --compile-bytecode

EXPOSE 80

ARG ELIXIR_VERSION

ENV ELIXIR_VERSION=$ELIXIR_VERSION \
    LXR_PROJ_DIR=/srv/elixir-data \
    PATH="/usr/local/elixir/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

FROM base AS test

RUN uv sync --frozen --no-cache

ENTRYPOINT ["pytest"]

FROM base

ENTRYPOINT ["/usr/sbin/apache2ctl", "-D", "FOREGROUND"]
