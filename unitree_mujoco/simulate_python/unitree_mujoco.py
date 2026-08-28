import time
import mujoco
import mujoco.viewer
from threading import Thread
import threading

from unitree_sdk2py.core.channel import ChannelFactoryInitialize
from unitree_sdk2py_bridge import UnitreeSdk2Bridge, ElasticBand

import config


locker = threading.Lock()

mj_model = mujoco.MjModel.from_xml_path(config.ROBOT_SCENE)
mj_data = mujoco.MjData(mj_model)


if config.ENABLE_ELASTIC_BAND:
    elastic_band = ElasticBand()

    if config.ROBOT == "h1" or config.ROBOT == "g1":
        band_attached_link = mj_model.body("torso_link").id
    else:
        band_attached_link = mj_model.body("base_link").id

    viewer = mujoco.viewer.launch_passive(
        mj_model,
        mj_data,
        key_callback=elastic_band.MujuocoKeyCallback,
    )
else:
    viewer = mujoco.viewer.launch_passive(mj_model, mj_data)


mj_model.opt.timestep = config.SIMULATE_DT
num_motor_ = mj_model.nu
dim_motor_sensor_ = 3 * num_motor_

time.sleep(0.2)


def SimulationThread():
    global mj_data, mj_model

    import traceback

    print("[SIM] Thread INVOCADO", flush=True)

    try:
        print("[SIM] Inicializando ChannelFactory...", flush=True)

        ChannelFactoryInitialize(
            config.DOMAIN_ID,
            config.INTERFACE
        )

        print("[SIM] ChannelFactory OK", flush=True)

        print("[SIM] Creando UnitreeSdk2Bridge...", flush=True)

        unitree = UnitreeSdk2Bridge(
            mj_model,
            mj_data
        )

        print("[SIM] Bridge OK", flush=True)

        if config.USE_JOYSTICK:
            print("[SIM] Inicializando joystick...", flush=True)

            unitree.SetupJoystick(
                device_id=0,
                js_type=config.JOYSTICK_TYPE
            )

        if config.PRINT_SCENE_INFORMATION:
            unitree.PrintSceneInformation()

        print(
            "[SIM] viewer.is_running() =",
            viewer.is_running(),
            flush=True
        )

        counter = 0

        print("[SIM] Entrando al while...", flush=True)

        while viewer.is_running():
            step_start = time.perf_counter()

            with locker:

                if config.ENABLE_ELASTIC_BAND:
                    if elastic_band.enable:
                        mj_data.xfrc_applied[
                            band_attached_link, :3
                        ] = elastic_band.Advance(
                            mj_data.qpos[:3],
                            mj_data.qvel[:3]
                        )

                # Avanzar la física
                mujoco.mj_step(
                    mj_model,
                    mj_data
                )

                counter += 1

                if counter % 100 == 0:
                    print(
                        "[SIM]",
                        "step =", counter,
                        "time =", round(mj_data.time, 3),
                        "ctrl =", [
                            round(float(x), 2)
                            for x in mj_data.ctrl[:3]
                        ],
                        "qpos =", [
                            round(float(x), 3)
                            for x in mj_data.qpos[7:10]
                        ],
                        flush=True
                    )

            time_until_next_step = (
                mj_model.opt.timestep
                - (time.perf_counter() - step_start)
            )

            if time_until_next_step > 0:
                time.sleep(time_until_next_step)

        print("[SIM] viewer cerrado - saliendo", flush=True)

    except BaseException:
        print(
            "\n[SIM] *** EXCEPCION EN SimulationThread ***",
            flush=True
        )
        traceback.print_exc()

def PhysicsViewerThread():
    while viewer.is_running():
        with locker:
            viewer.sync()

        time.sleep(config.VIEWER_DT)


if __name__ == "__main__":
    print("[MAIN] Creando threads...", flush=True)

    viewer_thread = Thread(
        target=PhysicsViewerThread,
        name="PhysicsViewerThread"
    )

    sim_thread = Thread(
        target=SimulationThread,
        name="SimulationThread"
    )

    print("[MAIN] Iniciando viewer thread...", flush=True)
    viewer_thread.start()

    print("[MAIN] Iniciando simulation thread...", flush=True)
    sim_thread.start()

    time.sleep(1)

    print(
        "[MAIN] viewer_thread alive:",
        viewer_thread.is_alive(),
        flush=True
    )

    print(
        "[MAIN] sim_thread alive:",
        sim_thread.is_alive(),
        flush=True
    )

    sim_thread.join()
    viewer_thread.join()
