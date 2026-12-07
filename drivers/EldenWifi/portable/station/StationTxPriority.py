"""Select WMM voice priority for EAPOL on the tested profile-ready runtime."""

from ProfileReadySource import derive


READY_SHA = '3134fe2a0ee29a1660b08d289ce765f96f57a6ae75e1c7f62c1fcf9add4fed39'


def station(data):
    send = '        const bool sent=dpSend(dp,{owner_io.owner,owner_io.read,owner_io.write},f->bytes,f->length);'
    replacement = '''        // mac80211 classifies control-port traffic as voice when the peer uses WMM.
        const uint32_t normal_tid=dp.tid;
        if(f->eapol&&sta.phy.qos)dp.tid=7;
''' + send + '''
        dp.tid=normal_tid;'''
    return derive(data, READY_SHA, [(send, replacement)])
