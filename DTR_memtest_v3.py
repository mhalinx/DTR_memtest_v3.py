###########################################################################
# 01/08/2024                                                              #
# Owner: Kok, Timothy                                                     #
# Version 1.1                                                             #
###########################################################################
##                                                                       ##
##              INTEL CORPORATION PROPRIETARY INFORMATION                ##
##  This software is supplied under the terms of a license agreement or  ##
##  nondisclosure agreement with Intel Corporation and may not be copied ##
##  or disclosed except in accordance with the terms of that agreement.  ##
##                                                                       ##
##      Copyright (c) 2024 Intel Corporation. All Rights Reserved.       ##
##                                                                       ##
###########################################################################
# Purpose: This Script interfaces with INTEC to perform temperature       #
# drifts and voltage rails read/set during EFI Memtest runs.              #
# Extra redundancies is added to increase Nevo/INTEC operation stability  #
# and robustness.                                                         #
###########################################################################

import random
import re
import socket as _socket
import os
import shutil
import subprocess
import argparse
from datetime import datetime, timedelta, timezone
import time
import sys
from pysvtools import test_lib
import concurrent.futures
from multiprocessing import Process, Pipe
import multiprocessing

sys.path.append(r'C:\validation\windows-test-content\memory')
sys.path.append(r'C:\validation\windows-test-content\val_common\python_utils')
from common.logger_module import get_logger
from common.Automation import KnobsProgrammer as progger
from common.Automation import memtest_checker
from common.Automation.KnobsProgrammer import cdie_temp
from common.Automation.KnobsProgrammer import cdie_temp_nvl
from mtl_s.host import TargetStatus as dumper
from evtar.ux import vih

stop_flag = False

# Nevo related scripts
def readvoltage():
    
    vdd2_value = vcc1p8_value = 'N/A'

    cmd = r"""
from evtar.ux import vih
a = vih.VoltageDcMeasurements('VDD2_CPU').VoltageDcGet()
b = vih.VoltageDcMeasurements('VCC1P8_QUIET_1').VoltageDcGet()
print(f"VDD2_CPU: {a}")
print(f"VCC1P8_QUIET_1: {b}")
"""

    for retry in range(8):
        try:
            logger.debug(f"NevoRead retry={retry}")
            logger.warning(f"Attempting to read voltages ...")
            result = subprocess.run([sys.executable, "-c", cmd], stdout=subprocess.PIPE, text=True, timeout=120)
            nevo_output = result.stdout.strip()

            if result.returncode == 0:
                vdd2_cpu_match = re.search(r'VDD2_CPU:\s*([\d.]+)', nevo_output)
                vcc1p8_quiet_1_match = re.search(r'VCC1P8_QUIET_1:\s*([\d.]+)', nevo_output)
                vdd2_value = float(vdd2_cpu_match.group(1)) if vdd2_cpu_match else None
                vcc1p8_value = float(vcc1p8_quiet_1_match.group(1)) if vcc1p8_quiet_1_match else None
                logger.info("VDD2 and VCC1P8 were read successfully !")
                break
               
            elif result.returncode != 0:
                logger.warning("Failed to perform Nevo Read")
                time.sleep(30)

        except Exception as e:
            logger.error(f'ReadVoltage Exception occured: {e}| Postcode: {test_lib.post_code()}')
     
    logger.info(f"Nevo Read - VDD2: {vdd2_value} | VCC1P8: {vcc1p8_value}")    
    return vdd2_value, vcc1p8_value

def setvoltage(vdd2_cpu_voltage = 1.1, vcc1p8_quiet_1_voltage = 1.8):
    
    # Allowed ranges
    vdd2_min = 1.045
    vdd2_max = 1.17075
    vcc1p8_min = 1.71
    vcc1p8_max = 1.89
    vdd2_valid = vcc1p8_valid = False
    cmd = f"from evtar.ux import vih; vih.VoltageDcControls('VDD2_CPU').VoltageDcSet({vdd2_cpu_voltage}); vih.VoltageDcControls('VCC1P8_QUIET_1').VoltageDcSet({vcc1p8_quiet_1_voltage})"
    
    # Ensure requested voltage is SAFE
    if vdd2_min <= vdd2_cpu_voltage <= vdd2_max:
        vdd2_valid = True       
    if vcc1p8_min <= vcc1p8_quiet_1_voltage <= vcc1p8_max:
        vcc1p8_valid = True

    if vdd2_valid == True and vcc1p8_valid == True:
        
        for retry in range(10):
            try:
                logger.debug(f"NevoSet retry={retry}")
                logger.warning(f"Requested voltages - VDD2: {vdd2_cpu_voltage} | VCC1p8: {vcc1p8_quiet_1_voltage}")
                result = subprocess.run([sys.executable, "-c", cmd], stdout=subprocess.PIPE, text=True, timeout=120)
                nevo_output = result.stdout.strip()

                if result.returncode == 0:
                    logger.info("VDD2 and VCC1P8 were set successfully !")
                    break
                    
                elif result.returncode != 0:
                    logger.warning(f"Failed to SET requested voltages ... | Postcode: {test_lib.post_code()}")
                    time.sleep(30)
            except subprocess.TimeoutExpired:
                logger.warning(f"SetVoltage Timeout Occured ... | Postcode: {test_lib.post_code()}")
                
    else:
        logger.error(f"Requested voltages are out of range !")
        return 1
        
    return result.returncode


def debug_detector():
    
    looper = 0
    memtest_data = "null"
    debug = False
    
    # Close existing connection if exists
    try:
        ser.close()
        print("Server closed successfully")
    except Exception:
        print('Unable to server close')
                  
    # Begin monitoring EFI strings
    for _ in range(4):
        try:
            print("Attempting connection to NSS server ...")
            ser = _socket.socket()
            ser.connect(("localhost", 55555))
            ser.setblocking(0)  
            print("NSS Connection Successfully Established !")                        
            break
        except (_socket.error, _socket.timeout):
            time.sleep(1)
    else:
        print("Failed to establish connection after multiple retries.")

    for _ in range(3):
        time.sleep(0.5)
        try:
            memtest_data = ser.recv(50).decode("utf-8")
            memtest_data = str(memtest_data)
            print(memtest_data)
        except _socket.error:
            memtest_data = "null"
            print('There was socket error stuff')
            
    if memtest_data == "null":
        debug = False
    else:
        debug = True

    return debug


def ps_intec_power_cycle():

    logger.info('Intec - Power cycling')
    test_lib.ps_toggle_port(int_port_index = 4, bol_on = False , str_device = 'Intec')
    time.sleep(15)
    test_lib.ps_toggle_port(int_port_index = 4, bol_on = True , str_device = 'Intec')
    time.sleep(15)
    return 0

def ps_rvp_power_cycle():

    logger.info('RVP - Power cycling')
    test_lib.ps_toggle_port(int_port_index = 0, bol_on = False , str_device = 'RVP')
    time.sleep(60)
    test_lib.ps_toggle_port(int_port_index = 0, bol_on = True , str_device = 'RVP')
    return 0

def set_temperature(temp = 25):

    sys.path.append(r'C:\validation\windows-test-content\memory')
    sys.path.append(r'C:\validation\windows-test-content\val_common\python_utils')
    from common.logger_module import get_logger

    
    # if 'logger' not in globals():   
        # logger = get_logger('IntecNevoController_set_temperature')
          
    ret = 0
    temp_sensor = 'Intec_Tjunction'
    cmd = rf"from evtar.ux import vih; Tj = vih.ThermalControls ('{temp_sensor}'); Tj.TemperatureSet({temp})"
 
    for retry in range(8):  

        global stop_flag

        try:
            logger.debug(f"Intec retry={retry}")
        except Exception as e:
            logger = get_logger('IntecNevoController_set_temperature')
            logger.debug(f"Intec retry={retry}")

        if stop_flag:
            logger.warning(f'Stop Flag - Enabled ... Exitting')
            stop_flag = False
            return 0
            
        result = subprocess.run([sys.executable, "-c", cmd], stdout=subprocess.PIPE, text=True)
        intec_output = result.stdout.strip()
               
        if stop_flag:
            logger.warning(f'Stop Flag - Enabled ... Exitting')
            stop_flag = False
            return 0

        if result.returncode == 0:
            logger.info(f'Temperature successfully set to {temp}°C !')
            stop_flag = False
            ret = 0
            break

        if 'Did not reach temperature before measurement timeout!' in intec_output:
            logger.warning('Temperature could not reach Set Point before measurement timeout...')
            logger.debug(intec_output)
            ret = 2
            break
               
        elif "Intec.UI process is already running" in intec_output or "Returned value corrupted" in intec_output or result.returncode != 0:
            try:
                ret = 1
                ps_intec_power_cycle()
                logger.debug(intec_output)
                # Perform taskkill
                os.system("taskkill /f /im InTec.UI.exe")
                
            except Exception as e:
                logger.warning(f'Exception occured during error handling: {e}')
    return ret

def run_memtest(memtest_config_cmd = '', NGA_test_duration = 3600, d1=-1, d2=-1, d3=-1, t1=-1, t2=-1, t3=-1, pvt=False, runtime_threshold=600, test_loops=30, warm_reset=False):

    # Power OFF SUT
    logger.warning('RVP - Powering OFF')
    test_lib.ps_toggle_port(int_port_index = 0, bol_on = False , str_device = 'RVP')
    test_duration = NGA_test_duration
    global stop_flag

    hours = round(test_duration // 3600)
    test_duration = round(test_duration - hours * 3600)
    minutes = round(test_duration // 60)
    test_duration = round(test_duration - minutes * 60)

    if NGA_test_duration < 60:
        logger.info(f"Running memtest for {test_duration} sec...")
    elif NGA_test_duration == 660:
        logger.warning(f"Test Duration is Disabled | Scheduled Loops: {test_loops} | Cycle Duration: {runtime_threshold//60} minutes")
    else:
        logger.info(f"Scheduled Test Duration(h:m:s) - {hours}:{minutes}:{test_duration}")

    memtest_running = booting = True
    lock1 = lock2 = True
    lock3 = Intec_check = debug_bios = False
    memtest_runtime = "00:00:00"
    memtest_data = '-1'
    error_reason = ""
    memtest_result = True
    hang_count = runtime_seconds = -600
    hang_threshold = 55
    first_boot = booting = bios_check = True
    threshold = time_elapsed = print_threshold = prev_data = loops = intec_stat = T = 0
    memtest_pass_data = first_pass = first_warmrst = first_totalrst = memtest_totalrst_data = memtest_warmrst_data = [0]
    StopOnError = True
    Tpoint = 2

    if pvt == True:
        T_init = t1
    else:
        T_init = 25

    # Initialize to 25°C at start of script
    logger.info(f'Initializing Intec temp to: {T_init}°C ...')
    
    # Send temperature set cmd
    executor = concurrent.futures.ThreadPoolExecutor()
    future = executor.submit(set_temperature, temp = T_init)
    time.sleep(5)
    
    # Wait for completion
    while future.done() == False:
        time.sleep(5)

    intec_stat = future.result()        
    
    if intec_stat != 0:
        logger.error('Failed to Control Intec ...') 
        print(f"Failed to Control Intec ... Exiting with error ... {600}", file=sys.stderr)
           
    # Power ON SUT
    logger.warning('RVP - Powering ON')
    test_lib.ps_toggle_port(int_port_index = 0, bol_on = True , str_device = 'RVP')
    time.sleep(10)

    # Begin logging cdie temperatures
    logger.info(f'Started logging Cdie temperatures ...')
    process_cdie_temp = multiprocessing.Process(target=cdie_temp)
    process_cdie_temp.start()

    start_time = time.time()
    sample = start_time
    logger.info(f"Memtest checker script start time: {start_time}")


    while memtest_running:
        
        PC = test_lib.post_code()
        time.sleep(0.7)
            
        if booting == True:
            # During MRC training
            while PC != '0000' and PC != '10AD' and PC != 'FFFF' and PC != '10A7' and PC != '109A' and PC != '10EE' and PC != '10B4': 
               
                PC = test_lib.post_code() 
                hang_count += 1
                logger.info(f"MRC Training Mode - {PC} | HangCount - {hang_count}")
                
                if debug_bios == True:
                    time.sleep(7)
                
                if bios_check == True:
                    debug_bios = debug_detector()
                    logger.warning(f'Debug BIOS: {debug_bios}')
                    bios_check = False
              
                if hang_count >= 300:
                    logger.error(f"MRC Training Hang Detected ! | PostCode - {PC}")
                    break

        if booting == True:
            PC = test_lib.post_code()
            
            if PC == '10A7' or PC == '109A' or PC == '1025' or PC == '1096' or PC == '10AD' or PC == '10B4':
                booting = False
                hang_count = -100 
                
                # Begin monitoring EFI strings
                for _ in range(10):
                    try:
                        logger.info("Attempting connection to NSS server ...")
                        ser = _socket.socket()
                        ser.connect(("localhost", 55555))
                        ser.setblocking(0)  
                        logger.info("NSS Connection Successfully Established !")                        
                        break
                    except (_socket.error, _socket.timeout):
                        time.sleep(1)
                else:
                    logger.error("Failed to establish connection after 10 retries.")
                    return False, "Connection Error"

                # DTR Mode is selected
                if pvt == False:
                    #Drive to t1 (85c / 0c) temperature at new cycle
                    T = t1    
                    logger.info(f'New Cycle: DTR is Enabled ... Driving Intec temp to t1: {T}°C ...')        
                    executor = concurrent.futures.ThreadPoolExecutor()
                    
                    # Send temperature set cmd
                    future = executor.submit(set_temperature, temp = T) 
                    Intec_check = True
                    sample = time.time()
                    Tpoint = 1
                         
        previous_runtime = memtest_runtime
       
        # Sample EFI Strings when not in Boot phase
        if booting == False:
            try:
                memtest_data = ser.recv(16384).decode("utf-8")
                memtest_data = str(memtest_data)
            except _socket.error:
                memtest_data = "-1"

        if r"fs0:\memtest_v1.4.8.efi" in memtest_data:
            runtime_seconds = 0
            hang_count = -8
            memtest_runtime = 'null'
            data_samp = re.search(r"-e", memtest_data)
            StopOnError = bool(data_samp)
            logger.info(f"Stop on error: {StopOnError}")
            booting = False
          
            # Find the parameters after ".efi"
            match = re.search(r'\.efi\s+(-[\w=]+(?:\s+-[\w=]+)*)', memtest_data)

            # Extract the parameters if found
            if match:
                parameters = match.group(1)
            else:
                parameters = ""

            combine = "fs0:\memtest_v1.4.8.efi " + str(parameters)
            logger.info(f"Test parameters: {combine}") 

        if "to directly boot." in memtest_data or "Mapping table" in memtest_data and booting == True:
            hang_count = -8
            memtest_runtime = 'null'
            runtime_seconds = 0
            booting = False 
            logger.info('In Boot menu ...')
            
            # Test duration is enabled
            if NGA_test_duration != 660:  
            
                time_elapsed = time.time() - start_time
                time_left = NGA_test_duration - time_elapsed
                dur_hours = round(time_elapsed // 3600)
                time_elapsed = round(time_elapsed - dur_hours * 3600)
                dur_minutes = round(time_elapsed // 60)
                time_elapsed = time_elapsed % 60
                logger.info(f"Current Test Duration (h:m:s) - {dur_hours}:{dur_minutes}:{time_elapsed}")
                hours_left = round(time_left // 3600)
                time_left = round(time_left - hours_left * 3600)
                minutes_left = round(time_left // 60)
                time_left = time_left % 60
                logger.info(f"Remaining Test Time (h:m:s) - {hours_left}:{minutes_left}:{time_left}")
               
        if "start system" in memtest_data and "reset" in memtest_data:
            logger.error('Bad startup.nsh setup | Script may fail !')

        if "total rst" in memtest_data:
            memtest_totalrst_data = re.findall(r"total rst\s+(\d+),", memtest_data)
            memtest_totalrst_data = [int(match) for match in memtest_totalrst_data]
            booting = False

        if "Pass" in memtest_data:
            memtest_pass_data = re.findall(r"Pass\s+(\d+)", memtest_data)
            memtest_pass_data = [int(match) for match in memtest_pass_data]
            booting = False

        if "warm rst" in memtest_data:
            memtest_warmrst_data = re.findall(r"warm rst\s+(\d+)", memtest_data)
            memtest_warmrst_data = [int(match) for match in memtest_warmrst_data]
            
            if first_boot == False:
                logger.info(f"Current Results - Total rst: {memtest_totalrst_data}    Pass: {memtest_pass_data}    Warm rst: {memtest_warmrst_data}")

            if first_boot == True:
                start_time = time.time()
                sample = start_time
                logger.warning(f"First Boot Detected | Launching Memtest Configurator")
                subprocess.run(memtest_config_cmd)
                time.sleep(5)
                first_pass = memtest_pass_data
                first_warmrst = memtest_warmrst_data
                first_totalrst = memtest_totalrst_data
                logger.info('Successful PowerCycle | Launching EFI Memtest ')
                
                # Begin monitoring EFI strings
                for _ in range(10):
                    try:
                        logger.info("Attempting connection to NSS server ...")
                        ser = _socket.socket()
                        ser.connect(("localhost", 55555))
                        ser.setblocking(0)  
                        logger.info("NSS Connection Successfully Established !")                        
                        break
                    except (_socket.error, _socket.timeout):
                        time.sleep(1)
                else:
                    logger.error("Failed to establish connection after 10 retries.")
                    return False, "Connection Error"
                    
                hang_count = 1
                first_boot = False
                booting = False
                stop_flag = False
                
        if "Runtime" in memtest_data:
            memtest_runtime_match = re.findall(r"\d+:\d+:\d+", memtest_data)

            if memtest_runtime_match:
                memtest_runtime = memtest_runtime_match[-1]
                h, m, s = map(int, memtest_runtime.split(':'))   
                runtime_seconds = h * 3600 + m * 60 + s

        if previous_runtime == memtest_runtime:
            threshold += 1
            print_threshold += 1
            if threshold >= 3:
                hang_count += 1
                
                if Tpoint == 1:
                    lock2 = True

                if Tpoint == 2:
                    lock3 = True
                    
                if Tpoint == 3:
                    lock1 = True
                    
                if print_threshold >= 30:
                    logger.info(f"Searching for Runtime: {hang_count} | Postcode: {test_lib.post_code()}")
                    print_threshold = 0
        else:
            threshold = 0
               
            if Tpoint == 1:
                lock2 = False
                lock1 = lock3 = True

            if Tpoint == 2:
                lock3 = False
                lock1 = lock2 = True
                
            if Tpoint == 3:
                lock1 = False
                lock2 = lock3 = True

        # Check for error messages in the received data
        error_messages = []
        if (
                "err:" in memtest_data
                or "Invalid:" in memtest_data
                or "cold reset" in memtest_data
                or "Can't find" in memtest_data
                or "start system warm reset" in memtest_data
        ):
              
            if "err:" in memtest_data:
                err_msgs = re.findall(
                    r"err:\s+(\d+\s+0\s+[\dA-F]+\s+[\dA-F]+\s+[\dA-F]+\s+\d+\s+\d+)",
                    memtest_data,
                )
                if err_msgs:
                    error_messages.extend(
                        err_msg.strip() for err_msg in err_msgs if err_msg.strip()
                    )
                else:
                    error_messages.append("Error detected")

            if "Invalid:" in memtest_data:
                error_messages.append("Invalid opcode")
                logger.error('Opcode Invalid')

            if "Can't find" in memtest_data:
                error_messages.append("Can't find image information")
                logger.error('Image error')
                logger.debug(memtest_data)

            if error_messages:
                joined_errors = "\n | ".join(error_messages).strip()
                logger.error(f"Memtest FAILED... Error detected: \n{joined_errors}")
                if StopOnError == True:
                    memtest_running = False
                error_reason = f"Error detected: {joined_errors}"
                memtest_result = False
                logger.info(f"Failures detected - Total rst: {memtest_totalrst_data}    Pass: {memtest_pass_data}    Warm rst: {memtest_warmrst_data}")

        # Check Intec success periodically
        if Intec_check and future.done() == True:
            Intec_check = False
            intec_stat = future.result()
            
            if intec_stat != 0:
                logger.error('Failed to Control Intec ...') 
                print(f"Failed to Control Intec ... Exiting with error ... {600}", file=sys.stderr)
                
                # Stop Cdie temperature logging
                process_cdie_temp.terminate()
                process_cdie_temp.join()
                logger.info(f'Stopped logging Cdie temperatures ...')          
                sys.exit(600)                    

        if time.time() - sample >= d2 and lock1 == False and future.done() == True:
            T = t3
            logger.info(f"set_temperature [temperature, duration]: [{T}°C, {float(d3/60)} mins]")
            executor = concurrent.futures.ThreadPoolExecutor()
            
            # Send temperature set cmd
            future = executor.submit(set_temperature, temp=T) 
            Intec_check = True
            sample = time.time()
            Tpoint = 2
           
        if time.time() - sample >= d1 and lock2 == False and future.done() == True: 
            T = t2
            logger.info(f"set_temperature [temperature, duration]: [{T}°C, {float(d2/60)} mins]")
            
            # Send temperature set cmd
            future = executor.submit(set_temperature, temp=T) 
            Intec_check = True
            sample = time.time()
            Tpoint = 3

        if time.time() - sample >= d3 and lock3 == False and future.done() == True:    
            T = t1
            logger.info(f"set_temperature [temperature, duration]: [{T}°C, {float(d1/60)} mins]")
            
            # Send temperature set cmd
            future = executor.submit(set_temperature, temp=T) 
            Intec_check = True
            sample = time.time()
            Tpoint = 1

        if hang_count > hang_threshold:
            memtest_result = False
            runtime_seconds = 0
            memtest_running = False
            error_reason = "HANG"
            logger.error(f"Hang Count exceeded threshold, runtime hang detected")
            logger.info(f"Test Ended - Total rst: {memtest_totalrst_data}    Pass: {memtest_pass_data}    Warm rst: {memtest_warmrst_data}")
            
            if first_boot == True:
                error_reason = "DNR"
                logger.error(f"Memtest did not Run")

        # Test duration is enabled
        if NGA_test_duration != 660:
            if time.time() - start_time > NGA_test_duration:
                logger.info(f"Checker ended at runtime: {memtest_runtime} h:m:s")
                memtest_running = False
                hours, minutes, seconds = map(int, memtest_runtime.split(":"))
                total_runtime_minutes = hours * 60 + minutes + seconds / 60
                if memtest_result == True:
                    error_reason = "No Error"
                logger.info(f"Test Ended with - Total rst: {memtest_totalrst_data}    Pass: {memtest_pass_data}    Warm rst: {memtest_warmrst_data}")

        # Test loops is enabled
        if "Memtest Done" in memtest_data:
            logger.info("Memtest PASSED...")
            memtest_result = True
            error_reason = "No Error"
            hang_count = -600
            booting = True
            
            # Increment the loop counter
            loops += 1
            logger.info(f"Loop {loops} completed successfully.")
                
            if loops >= test_loops:
                logger.info(f"Test has completed {loops} Loops ...")
                logger.info(f"Checker ended at runtime: {memtest_runtime} h:m:s")
                memtest_running = False
                hours, minutes, seconds = map(int, memtest_runtime.split(":"))
                total_runtime_minutes = hours * 60 + minutes + seconds / 60
                
                if memtest_result == True:
                    error_reason = "No Error"
                logger.info(f"Test Ended with - Total rst: {memtest_totalrst_data}    Pass: {memtest_pass_data}    Warm rst: {memtest_warmrst_data}")
                break
            
            memtest_data = "-1"  
            runtime_seconds = 0
            
            if warm_reset is True:
                logger.info(f"Performing Warm reset | Memtest Runtime: {memtest_runtime} h:m:s | Loops Elapsed: {loops}/{test_loops}")
                
                if pvt == False:            
                    while future.done() == False:
                        logger.warning(f"Terminating existing Intec process ...")
                        stop_flag = True
                        ps_intec_power_cycle()
                        time.sleep(15)           
                        
                    #DTR - Initialize to T_init during cold/warm reset
                    T = T_init
                    logger.info(f'Initializing Intec temp to: {T}°C ...')
                    intec_stat = set_temperature(temp=T)
                    lock1 = lock2 = lock3 = True
            
                memtest_command = ['python', r'C:\validation\windows-test-content\memory\mtl_s\host\memtest_configurator.py', '--WarmReset']
                
                # Run the command as a subprocess
                result = subprocess.run(memtest_command)
                
                booting = True
    
                # Begin monitoring EFI strings
                for _ in range(10):
                    try:
                        logger.info("Attempting connection to NSS server ...")
                        ser = _socket.socket()
                        ser.connect(("localhost", 55555))
                        ser.setblocking(0)  
                        logger.info("NSS Connection Successfully Established !")
                        logger.info("RVP is booting")
                        booting = True
                        break
                    except (_socket.error, _socket.timeout):
                        time.sleep(1)
                else:
                    logger.error("Failed to establish connection after 10 retries.")
                    return False, "Connection Error"
                    
                if intec_stat != 0:
                    logger.error('Failed to Control Intec ...') 
                    print(f"Failed to Control Intec ... Exiting with error ... {600}", file=sys.stderr)
                    
                    # Stop Cdie temperature logging
                    process_cdie_temp.terminate()
                    process_cdie_temp.join()
                    logger.info(f'Stopped logging Cdie temperatures ...')                              
                    sys.exit(600)
                    time.sleep(1)
                    
            # Warm reset is False        
            else:
                logger.info(f"Performing Cold reset | Memtest Runtime: {memtest_runtime} h:m:s | Loops Elapsed: {loops}/{test_loops}")
                
                # Power OFF RVP
                test_lib.ps_toggle_port(int_port_index=0, bol_on=False, str_device='RVP')
                logger.warning('RVP Manual Cycling - Powered OFF')
                booting = True
                
                if pvt == False:            
                    while future.done() == False:
                        logger.warning(f"Terminating existing Intec process ...")
                        stop_flag = True
                        ps_intec_power_cycle()
                        time.sleep(15)           
                        
                    # DTR - Initialize to T_init during cold/warm reset
                    T = T_init
                    logger.info(f'Initializing Intec temp to: {T}°C ...')
                    intec_stat = set_temperature(temp=T)
                    lock1 = lock2 = lock3 = True 
                
                # Power ON RVP
                time.sleep(15)
                logger.warning('RVP Manual Cycling - Powered ON')
                test_lib.ps_toggle_port(int_port_index=0, bol_on=True, str_device='RVP')
        
        if intec_stat != 0:
            logger.error('Failed to Control Intec ...') 
            print(f"Failed to Control Intec ... Exiting with error ... {600}", file=sys.stderr)
            
            # Stop Cdie temperature logging
            process_cdie_temp.terminate()
            process_cdie_temp.join()
            logger.info(f'Stopped logging Cdie temperatures ...')                              
            sys.exit(600)
        time.sleep(1)
    
    while future.done() == False:
        logger.warning(f"Terminating existing Intec process ...")
        stop_flag = True
        ps_intec_power_cycle()
        time.sleep(15)
    
    logger.info(f'Script Exit: Resetting Intec to 25°C | Postcode: {test_lib.post_code()}')
    set_temperature(temp=25)
    
    # Stop Cdie temperature logging
    process_cdie_temp.terminate()
    process_cdie_temp.join()
    logger.info(f'Stopped logging Cdie temperatures ...')
    return memtest_result, error_reason

# Function to edit startup.nsh file
def edit_startup_nsh(program_path):
    # Send 'ESC' key (ASCII code 27)
    send_special_key(b'\x1b')
    
    # Read responses for 15 seconds
    responses = read_responses(15)
    logger.debug(f"Responses after ESC key: {responses}")
    time.sleep(3)
    
    if 'Memtest Done' in responses:
        logger.info('Successfully Halted Memtest!')
        # Reset Memtest counters
        response = send_command('fs0:')
        logger.debug(f"Response after fs0: directory: {response}")      
    else:
        logger.warning('Error occurred Halting Memtest! Retrying once more...')
        time.sleep(3)      
        
        # Retry fs0 directory
        response = send_command('fs0:')
        logger.debug(f"Response after fs0: directory: {response}")      

    time.sleep(10)
    # Configure startup.nsh file
    response = send_command(f'echo "{program_path}" > startup.nsh')
    time.sleep(2)
    response = send_command('type startup.nsh')

    # Read startup.nsh file
    logger.debug(f"Responses after configuring .nsh file: {response}")

    if program_path in response:
        logger.info('Startup.nsh was successfully configured!')
    else:
        logger.warning('Error occurred configuring Startup.nsh!')      

def main():
    ap = argparse.ArgumentParser()
    group = ap.add_argument_group('required flags')
    group.add_argument('-t', '--time', dest='time', help='Overall test duration in minutes, default=11', default=11)
    group.add_argument("--disable_wos", action="store_true", help="If specified, SUT will not boot to Windows Operating System (WOS)")
    group.add_argument("--enable_pvt", action="store_true", help="If specified, temperature will NOT be initialized to 25°C during boot. Instead t1 will be used.")
    group.add_argument('-vdd2', type=float, help='VDD2 CPU Voltage, default=1.1v min=1.045 max=1.17075', default=1.1)
    group.add_argument('-vcc1p8', type=float, help='VCC1P8 Voltage, default=1.8v min=1.71 max=1.89', default=1.8)
    group.add_argument('-loop', dest='test_loops', required=True, help='Scheduled Memtest loops', default=30)
 
    group.add_argument('-m', type=str, default='BFC', help="Memtest m mask value")
    group.add_argument('-e', action='store_true', default=True, help="If specified, memtest will stop on error")
    group.add_argument('-p', type=str, default='30', help="Memtest loops value")
    group.add_argument('-r', type=str, default='1', help="Memtest r reset value")
    group.add_argument('-g', action='store_true', default=True, help="If specified, memtest will enable SAGV toggling")
    group.add_argument("--Setup", action="store_true", help="If specified, startup.nsh file will be overwritten.")
    group.add_argument("--Reset", action="store_true", help="If specified, Memtest counter will be reset.")
    group.add_argument("--WarmReset", action="store_true", help="Perform a warm reset")

    # Add an argument for the list of coordinates
    group.add_argument("-c", "--coordinates", nargs="+", type=str, required=False,
                        help="List of temperature (t) and duration (d) in coordinates format [t1,d1] [t2,d2] [t3,d3] - Example: [30,5] [40,5] [50,5] will result in temperature increment of 10°C from 30°C to 50°C every 5 minute interval")

    # Parse the arguments
    args = ap.parse_args()

    time_set1 = time_set2 = time_set3 = intec_stat = -1
    temp_set1 = temp_set2 = temp_set3 = -1 

    # VDD2 & VCC1P8 voltage values
    vdd2 = float(args.vdd2)
    vcc1p8 = float(args.vcc1p8)

    # Construct the memtest command
    memtest_command = ['python', r'C:\validation\windows-test-content\memory\mtl_s\host\memtest_configurator.py', '--Reset', '--Setup']
 
    # Add arguments to the command
    if args.m:
        memtest_command.append(f'-m={args.m}')
    if args.e:
        memtest_command.append('-e')
    if args.p:
        memtest_command.append(f'-p={args.p}')
    if args.r:
        memtest_command.append(f'-r={args.r}')
    if args.g:
        memtest_command.append('-g')
        
    # Set voltage rails
    stat = setvoltage(vdd2_cpu_voltage=vdd2, vcc1p8_quiet_1_voltage=vcc1p8)
    
    if stat == True:
        logger.error('Unable to set requested voltages')
            
    vdd2, vcc1p8 = readvoltage()
    
    # Extract the coordinates from the argument
    
    def parse_coordinates(coordinate_str):
        try:
            return map(int, coordinate_str.strip("[]").split(","))
        except ValueError as e:
            logger.error(f"Invalid coordinate format: {coordinate_str}. Please ensure it is in the format [temperature,duration]. Error: {e}")
            sys.exit(1)

    if len(args.coordinates) >= 1:
        temp_set1, time_set1 = parse_coordinates(args.coordinates[0])
    if len(args.coordinates) >= 2:
        temp_set2, time_set2 = parse_coordinates(args.coordinates[1])
    if len(args.coordinates) >= 3:
        temp_set3, time_set3 = parse_coordinates(args.coordinates[2])
    else:
        logger.error("Insufficient coordinates provided. Please provide at least three sets of coordinates.")
        sys.exit(1)

    # Convert to secs
    time_set1 *= 60
    time_set2 *= 60
    time_set3 *= 60
    test_length = int(args.time) * 60
    #cycle_duration = int(args.cycle_duration) * 60
    loops = int(args.test_loops)

    if args.enable_pvt:
        T_init = temp_set1
        logger.warning(f"PVT is enabled - T_init: {T_init}°C")
    else:
        T_init = 25
        logger.warning(f"PVT is disabled - T_init: {T_init}°C")

    # Kill Putty
    subprocess.run(['taskkill', '/im', 'putty.exe', '/F'], shell=True)
    time.sleep(1)

    # Start fresh NSS session
    progger.NssEnv()

    logger.info(f"Intec settings [temperature, duration]: [{temp_set1}°C, {float(time_set1/60)} mins] [{temp_set2}°C, {float(time_set2/60)} mins] [{temp_set3}°C, {float(time_set3/60)} mins]")

    # Begin Memtest monitoring
    result, reason = run_memtest(memtest_config_cmd = memtest_command,
        NGA_test_duration=test_length,
        d1=time_set1,
        d2=time_set2,
        d3=time_set3,
        t1=temp_set1,
        t2=temp_set2,
        t3=temp_set3,
        pvt=args.enable_pvt,
        test_loops=loops,
        warm_reset=args.WarmReset #(args.r == '2') or 
    )

    # Collect result cycles from DTR log file
    cycles = memtest_checker.efi_result(time_set=test_length)
    cycles = f"{cycles}\n\n{reason}"

    # Collect MCA/ECC dumps
    #cmd = "python -c \"import sys; sys.path.append(r'C:\\validation\\windows-test-content\\memory\\mtl_s\\host'); import TargetStatus; TargetStatus.HangAction(EFI=True)\""
    #subprocess.Popen(cmd, shell=True)
    #time.sleep(150)
    time.sleep(20)

    if args.disable_wos:
        memtest_checker.generate_report(result, cycles)
        return 0

    # Start fresh putty/nss session
    logger.info('Restarting NSS, Launching new Putty session')
    progger.NssEnv()

    # Reboot target
    ps_rvp_power_cycle()

    # Reboot to WOS
    status = progger.os_booter()
    status = 'BOOTED'

    if status == 'BOOTED' or 'BOOTED with IP mismatch':
        logger.info(f"OSBooter status: {status}")
        memtest_checker.generate_report(result, cycles)
    else:
        logger.error('OS_Booter Failed ...')
        print(f"Failed to reboot SUT to WOS ... {800}", file=sys.stderr)
        sys.exit(800)

if __name__ == '__main__':
    stop_flag = False
    logger = get_logger(os.path.basename(__file__).split('.')[0])
    main()