"""Select WMM voice priority for EAPOL on the tested profile-ready runtime."""

from ProfileReadySource import derive


READY_SHA = 'c0032ca727425057211c906bd5d34053e8ecc37c06d0201d784b65a36a2d440d'


def station(data):
    send = '        const bool sent=dpSend(dp,{owner_io.owner,owner_io.read,owner_io.write},f->bytes,f->length);'
    replacement = '''        // mac80211 classifies control-port traffic as voice when the peer uses WMM.
        const uint32_t normal_tid=dp.tid;
        if(f->eapol&&sta.phy.qos)dp.tid=7;
''' + send + '''
        dp.tid=normal_tid;'''
    return derive(data, READY_SHA, [(send, replacement)])
