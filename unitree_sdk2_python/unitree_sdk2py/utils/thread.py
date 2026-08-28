import sys
import os
import errno
import ctypes
import struct
import threading
import time

from .future import Future

# timerfd solamente existe en Linux
if sys.platform.startswith("linux"):
    from .timerfd import *


class Thread(Future):
    def __init__(self, target=None, name=None, args=(), kwargs=None):
        super().__init__()

        self.__target = target
        self.__args = args
        self.__kwargs = {} if kwargs is None else kwargs

        self.__thread = threading.Thread(
            target=self.__ThreadFunc,
            name=name,
            daemon=True
        )

    def Start(self):
        return self.__thread.start()

    def GetId(self):
        return self.__thread.ident

    def GetNativeId(self):
        return self.__thread.native_id

    def __ThreadFunc(self):
        value = None

        try:
            value = self.__target(*self.__args, **self.__kwargs)
            self.Ready(value)

        except Exception:
            info = sys.exc_info()

            self.Fail(
                f"[Thread] target func raise exception: "
                f"name={info[0].__name__}, "
                f"args={str(info[1].args)}"
            )


class RecurrentThread(Thread):

    def __init__(
        self,
        interval: float = 1.0,
        target=None,
        name=None,
        args=(),
        kwargs=None
    ):
        self.__quit = False
        self.__inter = interval

        self.__loopTarget = target
        self.__loopArgs = args
        self.__loopKwargs = {} if kwargs is None else kwargs

        # Permite interrumpir inmediatamente la espera en Windows
        self.__quit_event = threading.Event()

        if interval is None or interval <= 0.0:
            super().__init__(
                target=self.__LoopFunc_0,
                name=name
            )
        else:
            super().__init__(
                target=self.__LoopFunc,
                name=name
            )

    def Wait(self, timeout: float = None):
        self.__quit = True
        self.__quit_event.set()

        return super().Wait(timeout)

    def __RunTarget(self):
        try:
            self.__loopTarget(
                *self.__loopArgs,
                **self.__loopKwargs
            )

        except Exception:
            info = sys.exc_info()

            print(
                f"[RecurrentThread] target func raise exception: "
                f"name={info[0].__name__}, "
                f"args={str(info[1].args)}"
            )

    def __LoopFunc(self):

        # ==========================================================
        # Linux
        # ==========================================================
        if sys.platform.startswith("linux"):

            # CLOCK_MONOTONIC = 1
            tfd = timerfd_create(1, 0)

            spec = itimerspec.from_seconds(
                self.__inter,
                self.__inter
            )

            timerfd_settime(
                tfd,
                0,
                ctypes.byref(spec),
                None
            )

            try:
                while not self.__quit:

                    self.__RunTarget()

                    try:
                        os.read(tfd, 8)

                    except OSError as e:
                        if e.errno != errno.EAGAIN:
                            raise

            finally:
                os.close(tfd)

            return

        # ==========================================================
        # Windows / macOS
        # ==========================================================

        next_tick = time.perf_counter()

        while not self.__quit:

            self.__RunTarget()

            next_tick += self.__inter

            remaining = next_tick - time.perf_counter()

            if remaining > 0:

                # Similar a sleep(), pero Wait() puede interrumpirlo
                self.__quit_event.wait(remaining)

            else:
                # Si el callback tardó más que el período,
                # resincronizamos para evitar acumular atraso.
                next_tick = time.perf_counter()

    def __LoopFunc_0(self):

        while not self.__quit:

            self.__RunTarget()
