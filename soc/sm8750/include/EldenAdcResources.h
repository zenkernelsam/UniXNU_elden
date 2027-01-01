/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
/* Original TB322FC SPMI v7.2 and ADC5 gen3 SDAM binding. The two USB
 * thermometers share an AMUX number but use different PMIC generations. */
#define ELDEN_ADC_SPMI_CORE 0x0c400000ULL
#define ELDEN_ADC_SPMI_CORE_BYTES 0x3000u
#define ELDEN_ADC_SPMI_OWNER 0x0c42d000ULL
#define ELDEN_ADC_SPMI_OWNER_BYTES 0x4000u
#define ELDEN_ADC_SPMI_OBSERVER 0x0c440000ULL
#define ELDEN_ADC_SPMI_WRITER 0x0c500000ULL
#define ELDEN_ADC_SPMI_VERSION 0x70020000u
#define ELDEN_ADC_SPMI_APIDS 896u
#define ELDEN_ADC_SPMI_EE 0u
#define ELDEN_ADC_SDAM_SID 0u
#define ELDEN_ADC_SDAM_BASE 0x9000u
#define ELDEN_ADC_USB1_SID 7u
#define ELDEN_ADC_USB2_SID 1u
#define ELDEN_ADC_USB_AMUX 0x47u
#define ELDEN_ADC_USB1_DECIMATION 1u
#define ELDEN_ADC_USB2_DECIMATION 2u
#define ELDEN_ADC_USB1_SETTLE 0u
#define ELDEN_ADC_USB2_SETTLE 2u
#define ELDEN_ADC_USB1_FULL_SCALE 65535u
#define ELDEN_ADC_USB2_FULL_SCALE 16384u
/* Goal 16.2A (G16.2-CPU-01): TB322FC read-only PMK8550/PM8550 VADC telemetry channels
 * (from stock dtbo_51; telemetry only, zero PMIC writes). */
#define ELDEN_ADC_QUIET_THERM_SID 0u
#define ELDEN_ADC_QUIET_THERM_AMUX 0x14bu /* pmk8550_quiet_therm (skin-therm) */
#define ELDEN_ADC_AP_THERM_SID 1u
#define ELDEN_ADC_AP_THERM_AMUX 0x144u    /* pm8550_ap_therm (telemetry) */
#define ELDEN_THERMAL_TLMM_GPIO3 0x0f103000ULL
#define ELDEN_THERMAL_GPIO2_SID 1u
#define ELDEN_THERMAL_GPIO2_BASE 0x8800u
#define ELDEN_DC_PMIC_SID 7u
#define ELDEN_DC_PATH_BASE 0x2700u
#define ELDEN_DC_USB_BASE 0x2900u
#define ELDEN_DC_LIMIT_BASE 0x2a00u
