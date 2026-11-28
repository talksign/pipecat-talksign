#
# Copyright 2026 Talksign
#
# SPDX-License-Identifier: Apache-2.0
#

"""Talksign sign language avatar for Pipecat."""

from ._version import __version__
from .video import TalksignVideoService

__all__ = ["TalksignVideoService", "__version__"]
