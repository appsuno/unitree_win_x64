"""
go2_policy_official_mujoco.py

Adaptador para usar una policy TorchScript entrenada para Go2 con el
unitree_mujoco OFICIAL, sin modificar el simulador.

Flujo:
  unitree_mujoco oficial -> rt/lowstate -> este script -> policy.pt
  -> rt/lowcmd -> unitree_mujoco oficial

Pensado para SIMULACION:
  - DDS domain = 1
  - autodeteccion de interfaz (Windows)
  - sin joystick
  - comando de velocidad por argumentos
"""

import argparse
import math
import os
import time
import threading

import numpy as np
import torch

from unitree_sdk2py.core.channel import (
    ChannelFactoryInitialize,
    ChannelPublisher,
    ChannelSubscriber,
)
from unitree_sdk2py.idl.default import unitree_go_msg_dds__LowCmd_
from unitree_sdk2py.idl.unitree_go.msg.dds_ import (
    LowCmd_ as LowCmdGo,
    LowState_ as LowStateGo,
)
from unitree_sdk2py.utils.crc import CRC


DOMAIN_ID = 1
CONTROL_DT = 0.02

LOWCMD_TOPIC = "rt/lowcmd"
LOWSTATE_TOPIC = "rt/lowstate"

JOINT2MOTOR_IDX = np.array(
    [3, 4, 5, 0, 1, 2, 9, 10, 11, 6, 7, 8],
    dtype=np.int32,
)

DEFAULT_ANGLES = np.array(
    [
        0.1, 0.8, -1.5,
        -0.1, 0.8, -1.5,
        0.1, 1.0, -1.5,
        -0.1, 1.0, -1.5,
    ],
    dtype=np.float32,
)

OBS_SCALE_ANG_VEL = 0.25
OBS_SCALE_DOF_POS = 1.0
OBS_SCALE_DOF_VEL = 0.05
COMMAND_SCALE = np.array([3.0, 2.0, 0.5], dtype=np.float32)
ACTION_SCALE = 0.25

NUM_ACTIONS = 12
NUM_OBS = 45

POLICY_KP = 20.0
POLICY_KD = 0.5
STAND_KP = 40.0
STAND_KD = 0.6

POS_STOP_F = 2.146e9
VEL_STOP_F = 16000.0


def gravity_orientation_from_quaternion(q):
    qw, qx, qy, qz = [float(v) for v in q]
    return np.array(
        [
            2.0 * (-qz * qx + qw * qy),
            -2.0 * (qz * qy + qw * qx),
            1.0 - 2.0 * (qw * qw + qz * qz),
        ],
        dtype=np.float32,
    )


def smoothstep(x):
    x = max(0.0, min(1.0, float(x)))
    return x * x * (3.0 - 2.0 * x)


class Go2PolicyController:
    def __init__(self, policy_path, vx, vy, yaw, duration):
        self.policy_path = os.path.abspath(policy_path)

        if not os.path.isfile(self.policy_path):
            raise FileNotFoundError(
                f"No existe la policy:\n  {self.policy_path}"
            )

        self.command = np.array([vx, vy, yaw], dtype=np.float32)
        self.duration = duration

        self.state_lock = threading.Lock()
        self.low_state = None

        self.low_cmd = unitree_go_msg_dds__LowCmd_()
        self.crc = CRC()

        self.previous_action = np.zeros(NUM_ACTIONS, dtype=np.float32)

        print(f"[POLICY] Cargando: {self.policy_path}", flush=True)
        self.policy = torch.jit.load(self.policy_path, map_location="cpu")
        self.policy.eval()

        with torch.inference_mode():
            test_obs = torch.zeros((1, NUM_OBS), dtype=torch.float32)
            result = self.policy(test_obs)

            if isinstance(result, tuple):
                result = result[0]

            result = result.detach().cpu().numpy().reshape(-1)

            if result.size != NUM_ACTIONS:
                raise RuntimeError(
                    f"La policy devuelve {result.size} acciones; "
                    "se esperaban 12."
                )

        print("[POLICY] Modelo OK: 45 observaciones -> 12 acciones.", flush=True)

        self.publisher = ChannelPublisher(LOWCMD_TOPIC, LowCmdGo)
        self.publisher.Init()

        self.subscriber = ChannelSubscriber(LOWSTATE_TOPIC, LowStateGo)
        self.subscriber.Init(self._low_state_handler, 10)

        self._init_lowcmd()

    def _init_lowcmd(self):
        self.low_cmd.head[0] = 0xFE
        self.low_cmd.head[1] = 0xEF
        self.low_cmd.level_flag = 0xFF
        self.low_cmd.gpio = 0

        for i in range(12):
            self.low_cmd.motor_cmd[i].mode = 0x0A
            self.low_cmd.motor_cmd[i].q = POS_STOP_F
            self.low_cmd.motor_cmd[i].dq = VEL_STOP_F
            self.low_cmd.motor_cmd[i].kp = 0.0
            self.low_cmd.motor_cmd[i].kd = 0.0
            self.low_cmd.motor_cmd[i].tau = 0.0

    def _low_state_handler(self, msg):
        with self.state_lock:
            self.low_state = msg

    def _get_state(self):
        with self.state_lock:
            return self.low_state

    def wait_for_state(self, timeout=10.0):
        print("[DDS] Esperando rt/lowstate...", flush=True)
        deadline = time.perf_counter() + timeout

        while True:
            state = self._get_state()

            if state is not None:
                print("[DDS] LowState recibido.", flush=True)
                return

            if time.perf_counter() > deadline:
                raise TimeoutError(
                    "No llega rt/lowstate. Verifica que unitree_mujoco.py "
                    "este abierto con DOMAIN_ID=1."
                )

            time.sleep(0.02)

    def send_cmd(self):
        self.low_cmd.crc = self.crc.Crc(self.low_cmd)
        self.publisher.Write(self.low_cmd)

    def measured_policy_q(self):
        state = self._get_state()
        q = np.zeros(NUM_ACTIONS, dtype=np.float32)

        for policy_idx, motor_idx in enumerate(JOINT2MOTOR_IDX):
            q[policy_idx] = float(state.motor_state[int(motor_idx)].q)

        return q

    def move_to_default_pose(self, seconds=2.0):
        start_q = self.measured_policy_q()
        steps = max(1, int(seconds / CONTROL_DT))

        print("[CTRL] Pasando a postura inicial...", flush=True)

        for step in range(steps):
            alpha = smoothstep((step + 1) / steps)
            target = start_q * (1.0 - alpha) + DEFAULT_ANGLES * alpha

            for policy_idx, motor_idx in enumerate(JOINT2MOTOR_IDX):
                m = self.low_cmd.motor_cmd[int(motor_idx)]
                m.q = float(target[policy_idx])
                m.dq = 0.0
                m.kp = STAND_KP
                m.kd = STAND_KD
                m.tau = 0.0

            self.send_cmd()
            time.sleep(CONTROL_DT)

        hold_end = time.perf_counter() + 1.0
        while time.perf_counter() < hold_end:
            for policy_idx, motor_idx in enumerate(JOINT2MOTOR_IDX):
                m = self.low_cmd.motor_cmd[int(motor_idx)]
                m.q = float(DEFAULT_ANGLES[policy_idx])
                m.dq = 0.0
                m.kp = STAND_KP
                m.kd = STAND_KD
                m.tau = 0.0

            self.send_cmd()
            time.sleep(CONTROL_DT)

        print("[CTRL] Postura inicial estable.", flush=True)

    def build_observation(self):
        state = self._get_state()

        qj = np.zeros(NUM_ACTIONS, dtype=np.float32)
        dqj = np.zeros(NUM_ACTIONS, dtype=np.float32)

        for policy_idx, motor_idx in enumerate(JOINT2MOTOR_IDX):
            motor_state = state.motor_state[int(motor_idx)]
            qj[policy_idx] = float(motor_state.q)
            dqj[policy_idx] = float(motor_state.dq)

        gyro = np.asarray(
            state.imu_state.gyroscope,
            dtype=np.float32,
        ).reshape(3)

        quaternion = np.asarray(
            state.imu_state.quaternion,
            dtype=np.float32,
        ).reshape(4)

        ang_vel_obs = gyro * OBS_SCALE_ANG_VEL
        gravity_obs = gravity_orientation_from_quaternion(quaternion)
        q_obs = (qj - DEFAULT_ANGLES) * OBS_SCALE_DOF_POS
        dq_obs = dqj * OBS_SCALE_DOF_VEL
        cmd_obs = self.command * COMMAND_SCALE

        obs = np.empty(NUM_OBS, dtype=np.float32)
        obs[0:3] = ang_vel_obs
        obs[3:6] = gravity_obs
        obs[6:9] = cmd_obs
        obs[9:21] = q_obs
        obs[21:33] = dq_obs
        obs[33:45] = self.previous_action

        return obs

    def policy_step(self):
        obs = self.build_observation()
        obs_tensor = torch.from_numpy(obs).unsqueeze(0)

        with torch.inference_mode():
            result = self.policy(obs_tensor)

        if isinstance(result, tuple):
            result = result[0]

        action = (
            result.detach()
            .cpu()
            .numpy()
            .reshape(-1)
            .astype(np.float32)
        )

        if action.size != NUM_ACTIONS:
            raise RuntimeError(
                f"Policy devolvio {action.size} acciones; se esperaban 12."
            )

        action = np.clip(action, -5.0, 5.0)
        target_q = DEFAULT_ANGLES + action * ACTION_SCALE

        for policy_idx, motor_idx in enumerate(JOINT2MOTOR_IDX):
            m = self.low_cmd.motor_cmd[int(motor_idx)]
            m.q = float(target_q[policy_idx])
            m.dq = 0.0
            m.kp = POLICY_KP
            m.kd = POLICY_KD
            m.tau = 0.0

        self.send_cmd()
        self.previous_action[:] = action

        return action

    def damping(self, seconds=1.0):
        print("[CTRL] Damping...", flush=True)
        end = time.perf_counter() + seconds

        while time.perf_counter() < end:
            for i in range(12):
                m = self.low_cmd.motor_cmd[i]
                m.q = POS_STOP_F
                m.dq = 0.0
                m.kp = 0.0
                m.kd = 2.0
                m.tau = 0.0

            self.send_cmd()
            time.sleep(CONTROL_DT)

    def run(self):
        print(
            "[CMD] "
            f"vx={self.command[0]:+.2f} m/s  "
            f"vy={self.command[1]:+.2f} m/s  "
            f"yaw={self.command[2]:+.2f} rad/s",
            flush=True,
        )

        self.wait_for_state()
        self.move_to_default_pose()

        input(
            "\nMuJoCo listo. Presiona ENTER para activar la policy "
            "(Ctrl+C para detener)..."
        )

        start = time.perf_counter()
        next_tick = start
        counter = 0

        try:
            while True:
                now = time.perf_counter()

                if self.duration > 0.0 and (now - start) >= self.duration:
                    print("[CTRL] Duracion cumplida.", flush=True)
                    break

                action = self.policy_step()
                counter += 1

                if counter % 50 == 0:
                    state = self._get_state()
                    rpy = np.asarray(state.imu_state.rpy, dtype=np.float32)
                    print(
                        "[RUN] "
                        f"t={now-start:6.1f}s  "
                        f"roll={math.degrees(float(rpy[0])):+5.1f}  "
                        f"pitch={math.degrees(float(rpy[1])):+5.1f}  "
                        f"a0={float(action[0]):+.2f}",
                        flush=True,
                    )

                next_tick += CONTROL_DT
                sleep_time = next_tick - time.perf_counter()

                if sleep_time > 0:
                    time.sleep(sleep_time)
                else:
                    next_tick = time.perf_counter()

        except KeyboardInterrupt:
            print("\n[CTRL] Interrumpido por usuario.", flush=True)

        finally:
            self.damping()


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Policy RL Go2 -> LowCmd para el unitree_mujoco oficial "
            "(simulacion DDS domain 1)."
        )
    )

    parser.add_argument(
        "--policy",
        required=True,
        help="Ruta al archivo TorchScript .pt de Go2.",
    )
    parser.add_argument(
        "--vx",
        type=float,
        default=0.4,
        help="Velocidad longitudinal deseada [m/s]. Default: 0.4",
    )
    parser.add_argument(
        "--vy",
        type=float,
        default=0.0,
        help="Velocidad lateral deseada [m/s].",
    )
    parser.add_argument(
        "--yaw",
        type=float,
        default=0.0,
        help="Velocidad angular deseada [rad/s].",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="Segundos de marcha; 0 = hasta Ctrl+C.",
    )

    return parser.parse_args()


def main():
    args = parse_args()

    print(f"[DDS] Inicializando DOMAIN_ID={DOMAIN_ID}", flush=True)
    ChannelFactoryInitialize(DOMAIN_ID)

    controller = Go2PolicyController(
        policy_path=args.policy,
        vx=args.vx,
        vy=args.vy,
        yaw=args.yaw,
        duration=args.duration,
    )

    controller.run()


if __name__ == "__main__":
    main()

