'use strict'
// The static walkthrough contains only frames from a fictional, isolated session.
const fixDesk=(()=>{
 const {view,live,badge,request,cash,save}=ops
 const api='/api/v1/paper/fix'
 const names={A:'Logon','0':'Heartbeat','1':'Test request','3':'Session reject','5':'Logout',D:'New order',
    F:'Cancel request',G:'Replace request',H:'Order inquiry','8':'Execution report','9':'Cancel reject',
    '2':'Resend request','4':'Sequence reset',j:'Business reject',U1:'Simulated flow',U2:'Flow complete'}
 const events={'0':'Accepted','4':'Cancelled','5':'Replaced','8':'Rejected',F:'Trade',G:'Trade correction',H:'Trade bust',I:'Order status'}
 Object.assign(names,{U3:'Venue adjustment',U4:'Risk mark',U5:'Mark updated'})
 const tags={8:'Protocol',9:'Body length',10:'Checksum',11:'Client order ID',14:'Cumulative qty',17:'Execution ID',
   31:'Last price',32:'Last qty',34:'Sequence',35:'Message',37:'Broker ID',38:'Order qty',39:'Order status',
   40:'Order type',41:'Original ID',44:'Limit price',49:'From',52:'UTC time',54:'Side',55:'Symbol',56:'To',
   58:'Reason',59:'Time in force',60:'Transact time',98:'Encryption',108:'Heartbeat',112:'Test ID',150:'Event',
   151:'Leaves qty',6:'Average price',434:'Response to',102:'Cancel reject',103:'Reject reason',
   7:'Begin sequence',16:'End sequence',36:'New sequence',43:'Possible duplicate',122:'Original time',123:'Gap fill'}
 tags[19]='Referenced execution'
 const marks={INFY:10000,RELIANCE:12500,TCS:20000}
 const frames=[{"stage":"ACTIVE","incoming":2,"outgoing":2,"trace":[{"direction":"IN","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=EDGEDESK|56=PAPER|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"OUT","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=PAPER|56=EDGEDESK|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"}],"recovery":{"gaps":0,"gap_fills":0,"replays":0,"duplicates":0,"reconnects":0,"recovered":0,"queued":0,"frames":2,"last_gap":null,"pending_reports":0},"reconciliation":{"venue":0,"reports":0,"matched":0,"shares":0,"gross":0,"duplicates":0,"exceptions":0,"rows":[]},"summary":{"cash":10000000,"available":10000000,"reserved":0,"cost":0,"market_value":0,"equity":10000000,"realized":0,"unrealized":0,"day_pnl":0,"day_start":10000000,"loss_locked":false,"open_orders":0},"positions":[],"integrity":{"ok":true,"errors":[]},"journal":[{"id":1,"order_id":null,"symbol":null,"memo":"Opening capital","debit":"Available cash","credit":"Capital","amount":10000000}],"depth":{"INFY":{"bids":[{"price":9995,"qty":40,"orders":1,"own":0},{"price":9990,"qty":60,"orders":1,"own":0},{"price":9985,"qty":100,"orders":1,"own":0}],"asks":[{"price":10000,"qty":40,"orders":1,"own":0},{"price":10005,"qty":60,"orders":1,"own":0},{"price":10010,"qty":100,"orders":1,"own":0}]},"RELIANCE":{"bids":[{"price":12495,"qty":40,"orders":1,"own":0},{"price":12490,"qty":60,"orders":1,"own":0},{"price":12485,"qty":100,"orders":1,"own":0}],"asks":[{"price":12500,"qty":40,"orders":1,"own":0},{"price":12505,"qty":60,"orders":1,"own":0},{"price":12510,"qty":100,"orders":1,"own":0}]},"TCS":{"bids":[{"price":19995,"qty":40,"orders":1,"own":0},{"price":19990,"qty":60,"orders":1,"own":0},{"price":19985,"qty":100,"orders":1,"own":0}],"asks":[{"price":20000,"qty":40,"orders":1,"own":0},{"price":20005,"qty":60,"orders":1,"own":0},{"price":20010,"qty":100,"orders":1,"own":0}]}},"limits":{"max_order":2500000,"max_symbol":5000000,"max_gross":10000000,"daily_loss":300000},"orders":[],"drop_copy":{"sequence":0,"matched":0,"differences":[],"events":[],"active":0,"duplicates":0},"risk":{"level":"NORMAL","gross":0,"equity":10000000,"day_pnl":0,"realized":0,"unrealized":0,"rows":[{"symbol":"INFY","mark":10000,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0},{"symbol":"RELIANCE","mark":12500,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0},{"symbol":"TCS","mark":20000,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0}],"gross_usage":0,"loss_usage":0,"alerts":[]}},{"stage":"ACTIVE","incoming":3,"outgoing":4,"trace":[{"direction":"IN","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=EDGEDESK|56=PAPER|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"OUT","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=PAPER|56=EDGEDESK|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"IN","seq":2,"time":"20250214-04:30:00.000","kind":"D","wire":"8=FIX.4.4|9=129|35=D|49=EDGEDESK|56=PAPER|34=2|52=20250214-04:30:00.000|11=BUY1|55=INFY|54=1|38=100|40=2|44=100.00|59=1|60=20250214-04:30:00.000|10=153|"},{"direction":"OUT","seq":2,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=166|35=8|49=PAPER|56=EDGEDESK|34=2|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000001|150=0|39=0|55=INFY|54=1|38=100|151=100|14=0|6=0.000000|60=20250214-04:30:00.000|10=070|"},{"direction":"OUT","seq":3,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=3|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000002|150=F|39=1|55=INFY|54=1|38=100|32=40|31=100.00|151=60|14=40|6=100.000000|60=20250214-04:30:00.000|10=145|"}],"recovery":{"gaps":0,"gap_fills":0,"replays":0,"duplicates":0,"reconnects":0,"recovered":0,"queued":0,"frames":5,"last_gap":null,"pending_reports":0},"reconciliation":{"venue":1,"reports":1,"matched":1,"shares":40,"gross":400000,"duplicates":0,"exceptions":0,"rows":[{"execution":"E000002","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"fields":[]}]},"summary":{"cash":9600000,"available":9000000,"reserved":600000,"cost":400000,"market_value":400000,"equity":10000000,"realized":0,"unrealized":0,"day_pnl":0,"day_start":10000000,"loss_locked":false,"open_orders":1},"positions":[{"qty":40,"cost":400000,"symbol":"INFY","reserved":0,"available":40,"avg_price":10000,"price":10000,"market_value":400000,"unrealized":0}],"integrity":{"ok":true,"errors":[]},"journal":[{"id":3,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":400000},{"id":2,"order_id":1,"symbol":"INFY","memo":"Reserve cash","debit":"Reserved cash","credit":"Available cash","amount":1000000},{"id":1,"order_id":null,"symbol":null,"memo":"Opening capital","debit":"Available cash","credit":"Capital","amount":10000000}],"depth":{"INFY":{"bids":[{"price":10000,"qty":60,"orders":1,"own":60},{"price":9995,"qty":40,"orders":1,"own":0},{"price":9990,"qty":60,"orders":1,"own":0},{"price":9985,"qty":100,"orders":1,"own":0}],"asks":[{"price":10005,"qty":60,"orders":1,"own":0},{"price":10010,"qty":100,"orders":1,"own":0}]},"RELIANCE":{"bids":[{"price":12495,"qty":40,"orders":1,"own":0},{"price":12490,"qty":60,"orders":1,"own":0},{"price":12485,"qty":100,"orders":1,"own":0}],"asks":[{"price":12500,"qty":40,"orders":1,"own":0},{"price":12505,"qty":60,"orders":1,"own":0},{"price":12510,"qty":100,"orders":1,"own":0}]},"TCS":{"bids":[{"price":19995,"qty":40,"orders":1,"own":0},{"price":19990,"qty":60,"orders":1,"own":0},{"price":19985,"qty":100,"orders":1,"own":0}],"asks":[{"price":20000,"qty":40,"orders":1,"own":0},{"price":20005,"qty":60,"orders":1,"own":0},{"price":20010,"qty":100,"orders":1,"own":0}]}},"limits":{"max_order":2500000,"max_symbol":5000000,"max_gross":10000000,"daily_loss":300000},"orders":[{"id":"P000001","client":"BUY1","ticket":1,"symbol":"INFY","side":"1","qty":100,"price":10000,"tif":"GTC","kind":"LIMIT","filled":40,"value":400000,"status":"PARTIAL"}],"drop_copy":{"sequence":1,"matched":1,"differences":[],"events":[{"execution":"E000002","active":true,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":40,"issues":[]}],"active":1,"duplicates":0},"risk":{"level":"NORMAL","gross":1000000,"equity":10000000,"day_pnl":0,"realized":0,"unrealized":0,"rows":[{"symbol":"INFY","mark":10000,"qty":40,"market":400000,"reserved":600000,"unrealized":0,"exposure":1000000,"usage":2000},{"symbol":"RELIANCE","mark":12500,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0},{"symbol":"TCS","mark":20000,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0}],"gross_usage":1000,"loss_usage":0,"alerts":[]}},{"stage":"ACTIVE","incoming":4,"outgoing":6,"trace":[{"direction":"IN","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=EDGEDESK|56=PAPER|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"OUT","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=PAPER|56=EDGEDESK|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"IN","seq":2,"time":"20250214-04:30:00.000","kind":"D","wire":"8=FIX.4.4|9=129|35=D|49=EDGEDESK|56=PAPER|34=2|52=20250214-04:30:00.000|11=BUY1|55=INFY|54=1|38=100|40=2|44=100.00|59=1|60=20250214-04:30:00.000|10=153|"},{"direction":"OUT","seq":2,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=166|35=8|49=PAPER|56=EDGEDESK|34=2|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000001|150=0|39=0|55=INFY|54=1|38=100|151=100|14=0|6=0.000000|60=20250214-04:30:00.000|10=070|"},{"direction":"OUT","seq":3,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=3|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000002|150=F|39=1|55=INFY|54=1|38=100|32=40|31=100.00|151=60|14=40|6=100.000000|60=20250214-04:30:00.000|10=145|"},{"direction":"IN","seq":3,"time":"20250214-04:30:00.000","kind":"U1","wire":"8=FIX.4.4|9=85|35=U1|49=EDGEDESK|56=PAPER|34=3|52=20250214-04:30:00.000|11=FLOW1|55=INFY|54=2|38=10|10=150|"},{"direction":"OUT","seq":4,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=4|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000003|150=F|39=1|55=INFY|54=1|38=100|32=10|31=100.00|151=50|14=50|6=100.000000|60=20250214-04:30:00.000|10=144|"},{"direction":"OUT","seq":5,"time":"20250214-04:30:00.000","kind":"U2","wire":"8=FIX.4.4|9=107|35=U2|49=PAPER|56=EDGEDESK|34=5|52=20250214-04:30:00.000|11=FLOW1|55=INFY|58=Simulated liquidity processed|10=026|"}],"recovery":{"gaps":0,"gap_fills":0,"replays":0,"duplicates":0,"reconnects":0,"recovered":0,"queued":0,"frames":8,"last_gap":null,"pending_reports":0},"reconciliation":{"venue":2,"reports":2,"matched":2,"shares":50,"gross":500000,"duplicates":0,"exceptions":0,"rows":[{"execution":"E000003","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":10000,"cumulative":50},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":10000,"cumulative":50},"fields":[]},{"execution":"E000002","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"fields":[]}]},"summary":{"cash":9500000,"available":9000000,"reserved":500000,"cost":500000,"market_value":500000,"equity":10000000,"realized":0,"unrealized":0,"day_pnl":0,"day_start":10000000,"loss_locked":false,"open_orders":1},"positions":[{"qty":50,"cost":500000,"symbol":"INFY","reserved":0,"available":50,"avg_price":10000,"price":10000,"market_value":500000,"unrealized":0}],"integrity":{"ok":true,"errors":[]},"journal":[{"id":4,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":100000},{"id":3,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":400000},{"id":2,"order_id":1,"symbol":"INFY","memo":"Reserve cash","debit":"Reserved cash","credit":"Available cash","amount":1000000},{"id":1,"order_id":null,"symbol":null,"memo":"Opening capital","debit":"Available cash","credit":"Capital","amount":10000000}],"depth":{"INFY":{"bids":[{"price":10000,"qty":50,"orders":1,"own":50},{"price":9995,"qty":40,"orders":1,"own":0},{"price":9990,"qty":60,"orders":1,"own":0},{"price":9985,"qty":100,"orders":1,"own":0}],"asks":[{"price":10005,"qty":60,"orders":1,"own":0},{"price":10010,"qty":100,"orders":1,"own":0}]},"RELIANCE":{"bids":[{"price":12495,"qty":40,"orders":1,"own":0},{"price":12490,"qty":60,"orders":1,"own":0},{"price":12485,"qty":100,"orders":1,"own":0}],"asks":[{"price":12500,"qty":40,"orders":1,"own":0},{"price":12505,"qty":60,"orders":1,"own":0},{"price":12510,"qty":100,"orders":1,"own":0}]},"TCS":{"bids":[{"price":19995,"qty":40,"orders":1,"own":0},{"price":19990,"qty":60,"orders":1,"own":0},{"price":19985,"qty":100,"orders":1,"own":0}],"asks":[{"price":20000,"qty":40,"orders":1,"own":0},{"price":20005,"qty":60,"orders":1,"own":0},{"price":20010,"qty":100,"orders":1,"own":0}]}},"limits":{"max_order":2500000,"max_symbol":5000000,"max_gross":10000000,"daily_loss":300000},"orders":[{"id":"P000001","client":"BUY1","ticket":1,"symbol":"INFY","side":"1","qty":100,"price":10000,"tif":"GTC","kind":"LIMIT","filled":50,"value":500000,"status":"PARTIAL"}],"drop_copy":{"sequence":2,"matched":2,"differences":[],"events":[{"execution":"E000003","active":true,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":10,"issues":[]},{"execution":"E000002","active":true,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":40,"issues":[]}],"active":2,"duplicates":0},"risk":{"level":"NORMAL","gross":1000000,"equity":10000000,"day_pnl":0,"realized":0,"unrealized":0,"rows":[{"symbol":"INFY","mark":10000,"qty":50,"market":500000,"reserved":500000,"unrealized":0,"exposure":1000000,"usage":2000},{"symbol":"RELIANCE","mark":12500,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0},{"symbol":"TCS","mark":20000,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0}],"gross_usage":1000,"loss_usage":0,"alerts":[]}},{"stage":"ACTIVE","incoming":5,"outgoing":7,"trace":[{"direction":"IN","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=EDGEDESK|56=PAPER|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"OUT","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=PAPER|56=EDGEDESK|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"IN","seq":2,"time":"20250214-04:30:00.000","kind":"D","wire":"8=FIX.4.4|9=129|35=D|49=EDGEDESK|56=PAPER|34=2|52=20250214-04:30:00.000|11=BUY1|55=INFY|54=1|38=100|40=2|44=100.00|59=1|60=20250214-04:30:00.000|10=153|"},{"direction":"OUT","seq":2,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=166|35=8|49=PAPER|56=EDGEDESK|34=2|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000001|150=0|39=0|55=INFY|54=1|38=100|151=100|14=0|6=0.000000|60=20250214-04:30:00.000|10=070|"},{"direction":"OUT","seq":3,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=3|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000002|150=F|39=1|55=INFY|54=1|38=100|32=40|31=100.00|151=60|14=40|6=100.000000|60=20250214-04:30:00.000|10=145|"},{"direction":"IN","seq":3,"time":"20250214-04:30:00.000","kind":"U1","wire":"8=FIX.4.4|9=85|35=U1|49=EDGEDESK|56=PAPER|34=3|52=20250214-04:30:00.000|11=FLOW1|55=INFY|54=2|38=10|10=150|"},{"direction":"OUT","seq":4,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=4|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000003|150=F|39=1|55=INFY|54=1|38=100|32=10|31=100.00|151=50|14=50|6=100.000000|60=20250214-04:30:00.000|10=144|"},{"direction":"OUT","seq":5,"time":"20250214-04:30:00.000","kind":"U2","wire":"8=FIX.4.4|9=107|35=U2|49=PAPER|56=EDGEDESK|34=5|52=20250214-04:30:00.000|11=FLOW1|55=INFY|58=Simulated liquidity processed|10=026|"},{"direction":"IN","seq":4,"time":"20250214-04:30:00.000","kind":"F","wire":"8=FIX.4.4|9=120|35=F|49=EDGEDESK|56=PAPER|34=4|52=20250214-04:30:00.000|11=CANCEL1|41=BUY1|55=INFY|54=1|38=100|60=20250214-04:30:00.000|10=152|"},{"direction":"OUT","seq":6,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=178|35=8|49=PAPER|56=EDGEDESK|34=6|52=20250214-04:30:00.000|37=P000001|11=CANCEL1|41=BUY1|17=E000004|150=4|39=4|55=INFY|54=1|38=100|151=0|14=50|6=100.000000|60=20250214-04:30:00.000|10=007|"}],"recovery":{"gaps":0,"gap_fills":0,"replays":0,"duplicates":0,"reconnects":0,"recovered":0,"queued":0,"frames":10,"last_gap":null,"pending_reports":0},"reconciliation":{"venue":2,"reports":2,"matched":2,"shares":50,"gross":500000,"duplicates":0,"exceptions":0,"rows":[{"execution":"E000003","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":10000,"cumulative":50},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":10000,"cumulative":50},"fields":[]},{"execution":"E000002","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"fields":[]}]},"summary":{"cash":9500000,"available":9500000,"reserved":0,"cost":500000,"market_value":500000,"equity":10000000,"realized":0,"unrealized":0,"day_pnl":0,"day_start":10000000,"loss_locked":false,"open_orders":0},"positions":[{"qty":50,"cost":500000,"symbol":"INFY","reserved":0,"available":50,"avg_price":10000,"price":10000,"market_value":500000,"unrealized":0}],"integrity":{"ok":true,"errors":[]},"journal":[{"id":5,"order_id":1,"symbol":"INFY","memo":"Release reservation","debit":"Available cash","credit":"Reserved cash","amount":500000},{"id":4,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":100000},{"id":3,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":400000},{"id":2,"order_id":1,"symbol":"INFY","memo":"Reserve cash","debit":"Reserved cash","credit":"Available cash","amount":1000000},{"id":1,"order_id":null,"symbol":null,"memo":"Opening capital","debit":"Available cash","credit":"Capital","amount":10000000}],"depth":{"INFY":{"bids":[{"price":9995,"qty":40,"orders":1,"own":0},{"price":9990,"qty":60,"orders":1,"own":0},{"price":9985,"qty":100,"orders":1,"own":0}],"asks":[{"price":10005,"qty":60,"orders":1,"own":0},{"price":10010,"qty":100,"orders":1,"own":0}]},"RELIANCE":{"bids":[{"price":12495,"qty":40,"orders":1,"own":0},{"price":12490,"qty":60,"orders":1,"own":0},{"price":12485,"qty":100,"orders":1,"own":0}],"asks":[{"price":12500,"qty":40,"orders":1,"own":0},{"price":12505,"qty":60,"orders":1,"own":0},{"price":12510,"qty":100,"orders":1,"own":0}]},"TCS":{"bids":[{"price":19995,"qty":40,"orders":1,"own":0},{"price":19990,"qty":60,"orders":1,"own":0},{"price":19985,"qty":100,"orders":1,"own":0}],"asks":[{"price":20000,"qty":40,"orders":1,"own":0},{"price":20005,"qty":60,"orders":1,"own":0},{"price":20010,"qty":100,"orders":1,"own":0}]}},"limits":{"max_order":2500000,"max_symbol":5000000,"max_gross":10000000,"daily_loss":300000},"orders":[{"id":"P000001","client":"BUY1","ticket":1,"symbol":"INFY","side":"1","qty":100,"price":10000,"tif":"GTC","kind":"LIMIT","filled":50,"value":500000,"status":"CANCELLED"}],"drop_copy":{"sequence":2,"matched":2,"differences":[],"events":[{"execution":"E000003","active":true,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":10,"issues":[]},{"execution":"E000002","active":true,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":40,"issues":[]}],"active":2,"duplicates":0},"risk":{"level":"NORMAL","gross":500000,"equity":10000000,"day_pnl":0,"realized":0,"unrealized":0,"rows":[{"symbol":"INFY","mark":10000,"qty":50,"market":500000,"reserved":0,"unrealized":0,"exposure":500000,"usage":1000},{"symbol":"RELIANCE","mark":12500,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0},{"symbol":"TCS","mark":20000,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0}],"gross_usage":500,"loss_usage":0,"alerts":[]}},{"stage":"ACTIVE","incoming":6,"outgoing":8,"trace":[{"direction":"IN","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=EDGEDESK|56=PAPER|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"OUT","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=PAPER|56=EDGEDESK|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"IN","seq":2,"time":"20250214-04:30:00.000","kind":"D","wire":"8=FIX.4.4|9=129|35=D|49=EDGEDESK|56=PAPER|34=2|52=20250214-04:30:00.000|11=BUY1|55=INFY|54=1|38=100|40=2|44=100.00|59=1|60=20250214-04:30:00.000|10=153|"},{"direction":"OUT","seq":2,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=166|35=8|49=PAPER|56=EDGEDESK|34=2|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000001|150=0|39=0|55=INFY|54=1|38=100|151=100|14=0|6=0.000000|60=20250214-04:30:00.000|10=070|"},{"direction":"OUT","seq":3,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=3|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000002|150=F|39=1|55=INFY|54=1|38=100|32=40|31=100.00|151=60|14=40|6=100.000000|60=20250214-04:30:00.000|10=145|"},{"direction":"IN","seq":3,"time":"20250214-04:30:00.000","kind":"U1","wire":"8=FIX.4.4|9=85|35=U1|49=EDGEDESK|56=PAPER|34=3|52=20250214-04:30:00.000|11=FLOW1|55=INFY|54=2|38=10|10=150|"},{"direction":"OUT","seq":4,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=4|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000003|150=F|39=1|55=INFY|54=1|38=100|32=10|31=100.00|151=50|14=50|6=100.000000|60=20250214-04:30:00.000|10=144|"},{"direction":"OUT","seq":5,"time":"20250214-04:30:00.000","kind":"U2","wire":"8=FIX.4.4|9=107|35=U2|49=PAPER|56=EDGEDESK|34=5|52=20250214-04:30:00.000|11=FLOW1|55=INFY|58=Simulated liquidity processed|10=026|"},{"direction":"IN","seq":4,"time":"20250214-04:30:00.000","kind":"F","wire":"8=FIX.4.4|9=120|35=F|49=EDGEDESK|56=PAPER|34=4|52=20250214-04:30:00.000|11=CANCEL1|41=BUY1|55=INFY|54=1|38=100|60=20250214-04:30:00.000|10=152|"},{"direction":"OUT","seq":6,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=178|35=8|49=PAPER|56=EDGEDESK|34=6|52=20250214-04:30:00.000|37=P000001|11=CANCEL1|41=BUY1|17=E000004|150=4|39=4|55=INFY|54=1|38=100|151=0|14=50|6=100.000000|60=20250214-04:30:00.000|10=007|"},{"direction":"IN","seq":5,"time":"20250214-04:30:00.000","kind":"U3","wire":"8=FIX.4.4|9=113|35=U3|49=EDGEDESK|56=PAPER|34=5|52=20250214-04:30:00.000|11=AMEND|19=E000003|150=G|31=99.95|32=10|58=Price error|10=196|"},{"direction":"OUT","seq":7,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=207|35=8|49=PAPER|56=EDGEDESK|34=7|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000005|150=G|39=4|55=INFY|54=1|38=100|32=10|31=99.95|151=0|14=50|6=99.990000|60=20250214-04:30:00.000|58=Price error|19=E000003|10=058|"}],"recovery":{"gaps":0,"gap_fills":0,"replays":0,"duplicates":0,"reconnects":0,"recovered":0,"queued":0,"frames":12,"last_gap":null,"pending_reports":0},"reconciliation":{"venue":3,"reports":3,"matched":3,"shares":50,"gross":499950,"duplicates":0,"exceptions":0,"rows":[{"execution":"E000005","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":9995,"cumulative":50,"event":"G","ref":"E000003","reason":"Price error"},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":9995,"cumulative":50,"event":"G","ref":"E000003","reason":"Price error"},"fields":[]},{"execution":"E000003","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":10000,"cumulative":50},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":10000,"cumulative":50},"fields":[]},{"execution":"E000002","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"fields":[]}]},"summary":{"cash":9500050,"available":9500050,"reserved":0,"cost":499950,"market_value":500000,"equity":10000050,"realized":0,"unrealized":50,"day_pnl":50,"day_start":10000000,"loss_locked":false,"open_orders":0},"positions":[{"qty":50,"cost":499950,"symbol":"INFY","reserved":0,"available":50,"avg_price":9999,"price":10000,"market_value":500000,"unrealized":50}],"integrity":{"ok":true,"errors":[]},"journal":[{"id":6,"order_id":1,"symbol":"INFY","memo":"Correct E000003 / E000005","debit":"Available cash","credit":"Inventory","amount":50},{"id":5,"order_id":1,"symbol":"INFY","memo":"Release reservation","debit":"Available cash","credit":"Reserved cash","amount":500000},{"id":4,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":100000},{"id":3,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":400000},{"id":2,"order_id":1,"symbol":"INFY","memo":"Reserve cash","debit":"Reserved cash","credit":"Available cash","amount":1000000},{"id":1,"order_id":null,"symbol":null,"memo":"Opening capital","debit":"Available cash","credit":"Capital","amount":10000000}],"depth":{"INFY":{"bids":[{"price":9995,"qty":40,"orders":1,"own":0},{"price":9990,"qty":60,"orders":1,"own":0},{"price":9985,"qty":100,"orders":1,"own":0}],"asks":[{"price":10005,"qty":60,"orders":1,"own":0},{"price":10010,"qty":100,"orders":1,"own":0}]},"RELIANCE":{"bids":[{"price":12495,"qty":40,"orders":1,"own":0},{"price":12490,"qty":60,"orders":1,"own":0},{"price":12485,"qty":100,"orders":1,"own":0}],"asks":[{"price":12500,"qty":40,"orders":1,"own":0},{"price":12505,"qty":60,"orders":1,"own":0},{"price":12510,"qty":100,"orders":1,"own":0}]},"TCS":{"bids":[{"price":19995,"qty":40,"orders":1,"own":0},{"price":19990,"qty":60,"orders":1,"own":0},{"price":19985,"qty":100,"orders":1,"own":0}],"asks":[{"price":20000,"qty":40,"orders":1,"own":0},{"price":20005,"qty":60,"orders":1,"own":0},{"price":20010,"qty":100,"orders":1,"own":0}]}},"limits":{"max_order":2500000,"max_symbol":5000000,"max_gross":10000000,"daily_loss":300000},"orders":[{"id":"P000001","client":"BUY1","ticket":1,"symbol":"INFY","side":"1","qty":100,"price":10000,"tif":"GTC","kind":"LIMIT","filled":50,"value":499950,"status":"CANCELLED"}],"drop_copy":{"sequence":3,"matched":3,"differences":[],"events":[{"execution":"E000005","active":true,"event":"G","ref":"E000003","reason":"Price error","order":"P000001","symbol":"INFY","side":"1","price":9995,"qty":10,"issues":[]},{"execution":"E000003","active":false,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":10,"issues":[]},{"execution":"E000002","active":true,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":40,"issues":[]}],"active":2,"duplicates":0},"risk":{"level":"NORMAL","gross":500000,"equity":10000050,"day_pnl":50,"realized":0,"unrealized":50,"rows":[{"symbol":"INFY","mark":10000,"qty":50,"market":500000,"reserved":0,"unrealized":50,"exposure":500000,"usage":1000},{"symbol":"RELIANCE","mark":12500,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0},{"symbol":"TCS","mark":20000,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0}],"gross_usage":500,"loss_usage":0,"alerts":[]}},{"stage":"ACTIVE","incoming":7,"outgoing":9,"trace":[{"direction":"IN","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=EDGEDESK|56=PAPER|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"OUT","seq":1,"time":"20250214-04:30:00.000","kind":"A","wire":"8=FIX.4.4|9=68|35=A|49=PAPER|56=EDGEDESK|34=1|52=20250214-04:30:00.000|98=0|108=30|10=159|"},{"direction":"IN","seq":2,"time":"20250214-04:30:00.000","kind":"D","wire":"8=FIX.4.4|9=129|35=D|49=EDGEDESK|56=PAPER|34=2|52=20250214-04:30:00.000|11=BUY1|55=INFY|54=1|38=100|40=2|44=100.00|59=1|60=20250214-04:30:00.000|10=153|"},{"direction":"OUT","seq":2,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=166|35=8|49=PAPER|56=EDGEDESK|34=2|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000001|150=0|39=0|55=INFY|54=1|38=100|151=100|14=0|6=0.000000|60=20250214-04:30:00.000|10=070|"},{"direction":"OUT","seq":3,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=3|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000002|150=F|39=1|55=INFY|54=1|38=100|32=40|31=100.00|151=60|14=40|6=100.000000|60=20250214-04:30:00.000|10=145|"},{"direction":"IN","seq":3,"time":"20250214-04:30:00.000","kind":"U1","wire":"8=FIX.4.4|9=85|35=U1|49=EDGEDESK|56=PAPER|34=3|52=20250214-04:30:00.000|11=FLOW1|55=INFY|54=2|38=10|10=150|"},{"direction":"OUT","seq":4,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=184|35=8|49=PAPER|56=EDGEDESK|34=4|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000003|150=F|39=1|55=INFY|54=1|38=100|32=10|31=100.00|151=50|14=50|6=100.000000|60=20250214-04:30:00.000|10=144|"},{"direction":"OUT","seq":5,"time":"20250214-04:30:00.000","kind":"U2","wire":"8=FIX.4.4|9=107|35=U2|49=PAPER|56=EDGEDESK|34=5|52=20250214-04:30:00.000|11=FLOW1|55=INFY|58=Simulated liquidity processed|10=026|"},{"direction":"IN","seq":4,"time":"20250214-04:30:00.000","kind":"F","wire":"8=FIX.4.4|9=120|35=F|49=EDGEDESK|56=PAPER|34=4|52=20250214-04:30:00.000|11=CANCEL1|41=BUY1|55=INFY|54=1|38=100|60=20250214-04:30:00.000|10=152|"},{"direction":"OUT","seq":6,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=178|35=8|49=PAPER|56=EDGEDESK|34=6|52=20250214-04:30:00.000|37=P000001|11=CANCEL1|41=BUY1|17=E000004|150=4|39=4|55=INFY|54=1|38=100|151=0|14=50|6=100.000000|60=20250214-04:30:00.000|10=007|"},{"direction":"IN","seq":5,"time":"20250214-04:30:00.000","kind":"U3","wire":"8=FIX.4.4|9=113|35=U3|49=EDGEDESK|56=PAPER|34=5|52=20250214-04:30:00.000|11=AMEND|19=E000003|150=G|31=99.95|32=10|58=Price error|10=196|"},{"direction":"OUT","seq":7,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=207|35=8|49=PAPER|56=EDGEDESK|34=7|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000005|150=G|39=4|55=INFY|54=1|38=100|32=10|31=99.95|151=0|14=50|6=99.990000|60=20250214-04:30:00.000|58=Price error|19=E000003|10=058|"},{"direction":"IN","seq":6,"time":"20250214-04:30:00.000","kind":"U3","wire":"8=FIX.4.4|9=103|35=U3|49=EDGEDESK|56=PAPER|34=6|52=20250214-04:30:00.000|11=REVERSE|19=E000005|150=H|58=Venue reversal|10=020|"},{"direction":"OUT","seq":8,"time":"20250214-04:30:00.000","kind":"8","wire":"8=FIX.4.4|9=211|35=8|49=PAPER|56=EDGEDESK|34=8|52=20250214-04:30:00.000|37=P000001|11=BUY1|17=E000006|150=H|39=4|55=INFY|54=1|38=100|32=10|31=99.95|151=0|14=40|6=100.000000|60=20250214-04:30:00.000|58=Venue reversal|19=E000005|10=144|"}],"recovery":{"gaps":0,"gap_fills":0,"replays":0,"duplicates":0,"reconnects":0,"recovered":0,"queued":0,"frames":14,"last_gap":null,"pending_reports":0},"reconciliation":{"venue":4,"reports":4,"matched":4,"shares":40,"gross":400000,"duplicates":0,"exceptions":0,"rows":[{"execution":"E000006","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":9995,"cumulative":40,"event":"H","ref":"E000005","reason":"Venue reversal"},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":9995,"cumulative":40,"event":"H","ref":"E000005","reason":"Venue reversal"},"fields":[]},{"execution":"E000005","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":9995,"cumulative":50,"event":"G","ref":"E000003","reason":"Price error"},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":9995,"cumulative":50,"event":"G","ref":"E000003","reason":"Price error"},"fields":[]},{"execution":"E000003","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":10000,"cumulative":50},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":10,"price":10000,"cumulative":50},"fields":[]},{"execution":"E000002","status":"MATCHED","venue":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"report":{"order":"P000001","symbol":"INFY","side":"1","qty":40,"price":10000,"cumulative":40},"fields":[]}]},"summary":{"cash":9600000,"available":9600000,"reserved":0,"cost":400000,"market_value":400000,"equity":10000000,"realized":0,"unrealized":0,"day_pnl":0,"day_start":10000000,"loss_locked":false,"open_orders":0},"positions":[{"qty":40,"cost":400000,"symbol":"INFY","reserved":0,"available":40,"avg_price":10000,"price":10000,"market_value":400000,"unrealized":0}],"integrity":{"ok":true,"errors":[]},"journal":[{"id":7,"order_id":1,"symbol":"INFY","memo":"Bust E000005 / E000006","debit":"Available cash","credit":"Inventory","amount":99950},{"id":6,"order_id":1,"symbol":"INFY","memo":"Correct E000003 / E000005","debit":"Available cash","credit":"Inventory","amount":50},{"id":5,"order_id":1,"symbol":"INFY","memo":"Release reservation","debit":"Available cash","credit":"Reserved cash","amount":500000},{"id":4,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":100000},{"id":3,"order_id":1,"symbol":"INFY","memo":"Buy fill","debit":"Inventory","credit":"Reserved cash","amount":400000},{"id":2,"order_id":1,"symbol":"INFY","memo":"Reserve cash","debit":"Reserved cash","credit":"Available cash","amount":1000000},{"id":1,"order_id":null,"symbol":null,"memo":"Opening capital","debit":"Available cash","credit":"Capital","amount":10000000}],"depth":{"INFY":{"bids":[{"price":9995,"qty":40,"orders":1,"own":0},{"price":9990,"qty":60,"orders":1,"own":0},{"price":9985,"qty":100,"orders":1,"own":0}],"asks":[{"price":10005,"qty":60,"orders":1,"own":0},{"price":10010,"qty":100,"orders":1,"own":0}]},"RELIANCE":{"bids":[{"price":12495,"qty":40,"orders":1,"own":0},{"price":12490,"qty":60,"orders":1,"own":0},{"price":12485,"qty":100,"orders":1,"own":0}],"asks":[{"price":12500,"qty":40,"orders":1,"own":0},{"price":12505,"qty":60,"orders":1,"own":0},{"price":12510,"qty":100,"orders":1,"own":0}]},"TCS":{"bids":[{"price":19995,"qty":40,"orders":1,"own":0},{"price":19990,"qty":60,"orders":1,"own":0},{"price":19985,"qty":100,"orders":1,"own":0}],"asks":[{"price":20000,"qty":40,"orders":1,"own":0},{"price":20005,"qty":60,"orders":1,"own":0},{"price":20010,"qty":100,"orders":1,"own":0}]}},"limits":{"max_order":2500000,"max_symbol":5000000,"max_gross":10000000,"daily_loss":300000},"orders":[{"id":"P000001","client":"BUY1","ticket":1,"symbol":"INFY","side":"1","qty":100,"price":10000,"tif":"GTC","kind":"LIMIT","filled":40,"value":400000,"status":"CANCELLED"}],"drop_copy":{"sequence":4,"matched":4,"differences":[],"events":[{"execution":"E000006","active":false,"event":"H","ref":"E000005","reason":"Venue reversal","order":"P000001","symbol":"INFY","side":"1","price":9995,"qty":10,"issues":[]},{"execution":"E000005","active":false,"event":"G","ref":"E000003","reason":"Price error","order":"P000001","symbol":"INFY","side":"1","price":9995,"qty":10,"issues":[]},{"execution":"E000003","active":false,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":10,"issues":[]},{"execution":"E000002","active":true,"event":"F","ref":null,"reason":null,"order":"P000001","symbol":"INFY","side":"1","price":10000,"qty":40,"issues":[]}],"active":1,"duplicates":0},"risk":{"level":"NORMAL","gross":400000,"equity":10000000,"day_pnl":0,"realized":0,"unrealized":0,"rows":[{"symbol":"INFY","mark":10000,"qty":40,"market":400000,"reserved":0,"unrealized":0,"exposure":400000,"usage":800},{"symbol":"RELIANCE","mark":12500,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0},{"symbol":"TCS","mark":20000,"qty":0,"market":0,"reserved":0,"unrealized":0,"exposure":0,"usage":0}],"gross_usage":400,"loss_usage":0,"alerts":[]}}]
 const fields=raw=>Object.fromEntries(raw.split('|').filter(Boolean).map(t=>[t.slice(0,t.indexOf('=')),t.slice(t.indexOf('=')+1)]))
 const title=msg=>(msg[35]==='8'&&events[msg[150]])||names[msg[35]]||'Message'
 const time=t=>t.slice(9,17)
 const open=o=>['OPEN','PARTIAL'].includes(o.status)
 const button=(id,label,cls='',extra='')=>`<button type="button" data-fx="${id}" class="${cls}" ${extra}>${label}</button>`
 const metric=(name,v,hint)=>`<div><small>${name}</small><strong>${v}</strong><small>${hint}</small></div>`
 function depth(data){
  function side(rows,buy){
   return `<div class="${buy?'fx-book-buy':'fx-book-sell'}"><div class="fx-colhead"><small>${buy?'Bid':'Ask'} ₹</small><small>Shares</small></div>
    ${rows.map(r=>`<div class="fx-level" style="--pct:${Math.min(100,r.qty)}%"><span class="${buy?'up':'down'}">${(r.price/100).toFixed(2)}</span><span>${r.qty}${r.own?' •':''}</span></div>`).join('')||'<p>No levels</p>'}</div>`
  }
  return `<div class="fx-quote">${side(data.bids,true)}${side(data.asks,false)}</div>`
 }
 function reader(row){
  const pairs=fields(row.wire)
  return `<div class="row"><h2>Message inspector</h2><small>${esc(title(pairs))} · ${row.direction} #${row.seq} · UTC</small></div>
   <code class="fx-raw">${esc(row.wire)}</code>
   <div class="fx-fields">${Object.entries(pairs).map(([k,v])=>`<div><small>${esc(k)} · ${esc(tags[k]||'Value')}</small><strong>${esc(v)}</strong></div>`).join('')}</div>`
 }
 function tape(data,selected){
  return [...data].map((row,i)=>{
   const p=fields(row.wire)
   const detail=p[32]?' · '+p[32]+' @ '+p[31]:p[55]?' · '+p[55]:''
   return `<button type="button" data-wire="${i}" data-out="${row.direction==='OUT'?1:0}" class="${selected===i?'active':''}" aria-pressed="${selected===i}">
     <code>${row.direction} ${row.seq}</code><span>${esc(title(p)+detail)}</span><span>${esc(time(row.time))}</span></button>`
  }).reverse().join('')||'<p class="fx-note">Log on to inspect the first pair of FIX messages.</p>'
 }
 function options(pairs,value){
  return Object.entries(pairs).map(([key,label])=>`<option value="${key}" ${key===value?'selected':''}>${label}</option>`).join('')
 }
 function orderRows(s,canAct){
  return table(['Broker ID','Client ID','Instrument','Side','Status','Filled / total','Working','Avg price','Actions'],s.orders.map(o=>[
   `<code>${esc(o.id)}</code>`,esc(o.client),esc(o.symbol),o.side==='1'?'<b>Buy</b>':'<span class="down">Sell</span>',
   badge(o.status,o.status==='FILLED'?'ok':open(o)?'due':''),o.filled+' / '+o.qty,open(o)?o.qty-o.filled:0,
   o.filled?cash(o.value/o.filled):'—',
   canAct?`<div class="fx-actions">${['status',...(open(o)?['replace','cancel']:[])].map(a=>button(a,{status:'Query',replace:'Replace',cancel:'Cancel'}[a],'',`data-client="${esc(o.client)}"`)).join('')}</div>`:'—'
  ]),'Orders will appear here after the broker accepts a ticket.')
 }
 function lastResult(s){
  const rows=s.trace.slice(s.trace.findLastIndex(x=>x.direction==='IN')+1).map(r=>fields(r.wire))
  const rejection=rows.find(r=>r[150]==='8'||['9','j','3'].includes(r[35]))
  if(rejection)return ['Rejected · '+(rejection[58]||'Check the selected order.'),true]
  const report=rows.filter(r=>r[35]==='8').at(-1)
  if(report)return [title(report)+' · '+report[55]+' · '+report[14]+' of '+report[38]+' filled · '+report[151]+' working'+(report[58]?' · '+report[58]:''),false]
  const last=rows.at(-1)
  return [last?title(last)+(last[58]?' · '+last[58]:' received.'):'',false]
 }
 function audit(s,online,drill){
  const r=s.recovery,c=s.reconciliation
  const shown=entry=>entry?esc(entry.qty)+' × '+cash(entry.price):'—'
  const healthy=c.exceptions===0
  const detail=drill?`<div class="fx-drill" role="status">
    <div class="fx-line"><strong>Recovery test passed</strong><small>Separate TCP session · Your orders are unchanged</small></div>
    <ol>${drill.steps.map(step=>`<li>${esc(step)}</li>`).join('')}</ol>
    <div class="fx-line"><span>Missing reports <b>${drill.before.exceptions} → ${drill.reconciliation.exceptions}</b></span>
      <span>${drill.reconciliation.shares} shares matched</span><span>${drill.reconciliation.duplicates} duplicate ignored</span>
      <span>${cash(drill.summary.available)} available</span></div>
   </div>`:''
  return `<section class="fx-recon fx-orders">
    <div class="row"><div class="fx-line"><h2>Execution reconciliation</h2>
      ${badge(!healthy?c.exceptions+' open':c.venue?'All matched':'Awaiting fills',!healthy?'due':c.venue?'ok':'')}
      <small id="fx-sync">${online?'Checked on each fill':'Recorded session'}</small></div>
      ${online?button('recovery','Simulate connection failure'):''}</div>
    <div class="fx-counts">${metric('Matched reports',c.matched+' / '+c.venue,c.shares+' active shares · '+cash(c.gross))}
      ${metric('Open differences',`<span class="${healthy?'up':'down'}">${c.exceptions}</span>`,c.duplicates+' duplicate reports')}
      ${metric('FIX journal',r.frames+' frames',r.persistent?'Revision '+r.revision+' · '+r.restores+' restores':'Recorded frames')}
      ${metric('Recovery',r.recovered+' recovered',r.gaps+' gaps · '+r.replays+' replays · '+r.queued+' queued')}</div>
    ${detail}
    ${table(['Execution ID','Order ID','Symbol','Exchange fill','FIX report','Status','Differences'],c.rows.map(row=>{
     const f=row.venue||row.report
     return [`<code>${esc(row.execution)}</code>`,esc(f.order),esc(f.symbol)+' '+(f.side==='1'?'Buy':'Sell'),
      shown(row.venue),shown(row.report),badge(row.status,row.status==='MATCHED'?'ok':'due'),esc(row.fields.join(', ')||'—')]
    }),'Send a paper order to compare the first exchange fill with its FIX execution report.')}
    <p class="fx-note">All open differences and the latest 25 matches. Totals exclude superseded and busted trades.</p>
   </section>`
 }
 function riskBoard(s,r){
  const tone=r.level==='NORMAL'?'ok':'due'
  const gauge=(name,amt,limit,bp)=>`<div class="fx-gauge">
   <div><small>${esc(name)}</small><b>${(bp/100).toFixed(1)}%</b></div>
   <div class="fx-bar"><i style="width:${Math.min(100,bp/100)}%;background:var(${bp>=10000?'--r':bp>=8000?'--fx-warn':'--a'})"></i></div>
   <small>${cash(amt)} / ${cash(limit)}</small></div>`
  const peak=r.rows.reduce((a,b)=>a.usage>=b.usage?a:b)
  return `<div class="row"><div class="fx-line"><h2>Risk monitor</h2>${badge(r.level,tone)}
    <small id="fx-connection"></small></div><div class="fx-line"><small>Marked equity</small><strong>${cash(r.equity)}</strong>
    <small>Day P&amp;L</small><strong class="${r.day_pnl<0?'down':'up'}">${cash(r.day_pnl)}</strong></div></div>
   <div class="fx-gauges">${gauge('Gross exposure',r.gross,s.limits.max_gross,r.gross_usage)}
   ${gauge(peak.exposure?peak.symbol+' exposure':'Largest symbol',peak.exposure,s.limits.max_symbol,peak.usage)}
   ${gauge('Daily loss',Math.max(0,-r.day_pnl),s.limits.daily_loss,r.loss_usage)}</div>
   ${r.alerts.map(a=>`<div role="alert" class="fx-alert"><b>${esc(a.level)} · ${esc(a.label)}</b> ${a.count?esc(a.count)+' open':cash(a.amount)+' of '+cash(a.limit)}</div>`).join('')}`
 }
 function markControls(s,active){
  const r=s.risk
  return `<details id="fx-stress"><summary>Exposure by symbol${active?' · Simulate a price shock':''}</summary>
    ${table(['Symbol','Shares','Risk mark','Held cash','Exposure','Unrealized P&L'],r.rows.map(x=>[esc(x.symbol),x.qty,cash(x.mark),cash(x.reserved),cash(x.exposure),cash(x.unrealized)]))}
    ${active?`<form id="fx-mark" class="fx-mark"><label>Risk symbol<select id="fx-symbol">${options({INFY:'INFY',TCS:'TCS',RELIANCE:'RELIANCE'},'INFY')}</select></label>
     <label>Risk mark ₹<input id="fx-price" type="number" required step="0.05" min="0.05" max="1000000" value="${(r.rows[0].mark/100).toFixed(2)}"></label>
     <button type="submit">Apply risk mark</button>${button('clear-mark','Restore mark')}</form>`:''}
    <p class="fx-note">Marks are fictional and only affect monitoring. Exposure includes reserved buy cash. Warnings start at 80% of a limit.</p></details>`
 }
 function lifecycle(s,active,edit){
  const d=s.drop_copy, rows=d.events
  const state=row=>row.issues.length?'Check':row.active?'Active':row.event==='H'?'Busted':'Replaced'
  return `<section id="fx-lifecycle" class="fx-life fx-orders">
   <div class="row"><div class="fx-line"><h2>Trade lifecycle</h2>${badge(d.differences.length?'Review required':d.sequence?'Reconciled':'Waiting for fills',d.differences.length?'due':'ok')}</div>
    <small>Drop copy · VENUE → DROP · Sequence ${d.sequence}</small></div>
   <div class="fx-note">${d.matched} ${d.matched===1?"event agrees":"events agree"} across the exchange, broker and drop copy · ${d.active} active ${d.active===1?"fill":"fills"} · ${d.differences.length} ${d.differences.length===1?"difference":"differences"}</div>
   ${d.differences.map(x=>`<p class="fx-alert">${esc(x.execution)} · ${esc(x.issues.join(', '))}</p>`).join('')}
   ${edit?adjustment(edit):''}
   ${table(['Execution','Event','Reference','Instrument','Fill','State','Actions'],rows.map(r=>[
    `<code>${esc(r.execution)}</code>`,"<span>"+esc(({F:'Trade',G:'Correction',H:'Trade cancel'})[r.event])+"</span>"+(r.reason?`<br><small>${esc(r.reason)}</small>`:''),
    esc(r.ref||'—'),esc(r.symbol)+' '+(r.side==='1'?'Buy':'Sell'),r.qty+' × '+cash(r.price),badge(state(r),r.active?'ok':r.issues.length?'due':''),
    active&&r.active&&!r.issues.length?`<div class="fx-actions">${button('correct','Correct','',`data-exec="${esc(r.execution)}"`)}${button('bust','Bust trade','',`data-exec="${esc(r.execution)}"`)}</div>`:'—'
   ]),'Filled orders appear here. Corrections and trade cancellations keep the original execution visible.')}
   <div class="fx-foot"><small>Active fills determine holdings. A bust reverses a fill.</small>
    ${d.epoch&&d.sequence?button('copy-export','Export drop copy'):''}</div>
  </section>`
 }
 function adjustment(edit){
  const r=edit.row, bust=edit.action==='bust', p=edit.preview
  const reasons=bust?['Venue reversal','Duplicate fill','Booking error']:['Price error','Quantity error','Booking error']
  return `<form id="fx-adjust" class="fx-drill">
   <div class="row"><strong>${bust?'Bust trade':'Correct fill'} · ${esc(r.execution)} · ${esc(r.symbol)}</strong>${button('dismiss','Dismiss')}</div>
   <p>Original fill · ${r.qty} shares at ${cash(r.price)}. A quantity change withdraws any working remainder.</p>
   ${edit.error?`<p role="alert" class="fx-alert">${esc(edit.error)}</p>`:''}
   ${p?`<p>${bust?'Reverse the entire fill':edit.qty+' shares at '+cash(edit.price)} · ${esc(edit.reason)}</p>
    <div class="fx-counts">${metric('Available cash',cash(p.after.available),'Before '+cash(p.before.available))}
     ${metric('Reserved cash',cash(p.after.reserved),'Before '+cash(p.before.reserved))}
     ${metric('Realized P&L',cash(p.after.realized),'Before '+cash(p.before.realized))}
     ${metric('Risk after change',badge(p.risk.level,p.risk.level==='NORMAL'?'ok':'due'),p.adjustments+(p.adjustments===1?' ledger entry':' ledger entries'))}</div>
    <div class="fx-line">${button('apply',bust?'Confirm trade bust':'Confirm correction',bust?'':'ops-primary')+button('revise','Edit details')}</div>`:
   `<div class="fx-mark">${bust?'':`<label>Corrected shares<input name="units" type="number" min="1" max="999999" required value="${esc(edit.qty)}"></label>
    <label>Corrected price ₹<input name="rate" type="number" step="0.05" min="0.05" max="1000000" required value="${(edit.price/100).toFixed(2)}"></label>`}
    <label>Reason<select name="reason">${options(Object.fromEntries(reasons.map(k=>[k,k])),edit.reason)}</select></label>
    <button type="submit" ${edit.stale?"disabled":""}>Preview impact</button></div>`}
   </form>`
 }
 async function start(){
  const root=$('ops-49')
  root.classList.add('fx')
  const online=live()
  let state,selected=-1,step=3,loading=false,alert='',bad=false,probe='',confirm=false,drill=null
  const blank=()=>({symbol:'INFY',side:'1',qty:100,kind:'2',price:'100.00',tif:'1',flow:10,original:null})
  let ticket=blank()
  let edit=null,stream='Connecting…',socket,retry,watchdog,markOpen=false,markSymbol='INFY',latest=null
  const el=id=>root.querySelector('#fx-'+id)
  function orderTicket(s,active){
   const t=ticket
   if(!online)return `<h2>Order walkthrough</h2><p class="fx-note">Buy 100 INFY at ₹100.00. The first offer supplies 40 shares. A simulated seller fills another 10. Cancel the last 50.</p>
    <div class="fx-steps">${['1 · Logon','2 · Buy 100','3 · Sell flow','4 · Cancel','5 · Correct','6 · Bust'].map((label,i)=>button('step',label,i===step?'active':'',`data-step="${i}"`)).join('')}</div>
    <div class="fx-helper">To submit your own orders, start PaperDesk.cmd and open <a href="http://127.0.0.1:8787/#fix">the local FIX gateway</a>.</div>`
   return `<div class="row"><h2>${t.original?'Replace '+esc(t.original):'Order ticket'}</h2>${t.original?button('discard','Discard edit'):badge('Paper only','due')}</div>
    <form id="fx-form"><div class="fx-grid">
    <label>Symbol<select name="symbol" ${t.original?'disabled':''}>${options({INFY:'INFY',TCS:'TCS',RELIANCE:'RELIANCE'},t.symbol)}</select></label>
    <label>Side<select name="side" ${t.original?'disabled':''}>${options({1:'Buy',2:'Sell'},t.side)}</select></label>
    <label>Order type<select name="kind">${options({1:'Market',2:'Limit'},t.kind)}</select></label>
    <label>Time in force<select name="tif">${options(t.kind==='1'?{3:'IOC',4:'FOK'}:{1:'GTC',3:'IOC',4:'FOK'},t.tif)}</select></label>
    <label>Total shares<input name="qty" type="number" min="1" max="999999" step="1" required value="${esc(t.qty)}"></label>
    <label>Limit price ₹<input name="price" type="number" min="0.05" max="1000000" step="0.05" required value="${esc(t.price)}" ${t.kind==='1'?'disabled':''}></label></div>
    <button class="fx-full ops-primary" type="submit" ${active?'':'disabled'}>${t.original?'Submit replacement':t.side==='1'?'Send paper buy':'Send paper sell'}</button></form>
    <div class="fx-helper">${t.original?'Total shares include all previous fills.':`Per-order cap ${cash(s.limits.max_order)} · Long only`}</div>`
  }
  function render(){
   if(!root.isConnected)return
   if(!state){
    root.innerHTML=`<section role="alert">${esc(alert||'Opening simulator…')} ${alert?button('refresh','Retry'):''}</section>`
    return
   }
   const s=state,active=online&&s.stage==='ACTIVE',a=s.summary,t=ticket
   const message=selected>=0?s.trace[selected]:null
   const pos=s.positions.find(p=>p.symbol===t.symbol)
   root.innerHTML=`<div class="fx-session">
    <div class="fx-line">${badge(online?s.stage:'Recorded demo',active?'ok':'due')}<span class="fx-identity">EDGEDESK → PAPER</span><small>FIX 4.4</small></div>
    <div class="fx-actions"><button type="button" data-tab="50">Clearing &amp; netting</button><button type="button" data-tab="51">Margin Centre</button><button type="button" data-tab="52">Trade lifecycle</button>${online?button('probe','Run TCP test')+button('refresh','Refresh')+
      (s.stage==='NEW'?button('logon','Log on','ops-primary'):active?button('ping','Ping')+button('logout','Log out'):'')+
      (s.stage!=='NEW'?button('reset','New session'):''):''}${s.trace.length?button('export','Export tape'):''}</div></div>
    <p class="fx-subtitle">${online?'Saved automatically · Refresh after 30 minutes of inactivity to resume.':'Read-only replay · Select a step to see the order, fills and raw messages.'} All prices are fictional. Your main paper book is separate.</p>
    ${confirm?`<div class="fx-callout fx-error">Archive these messages and start with an empty order book? ${button('confirm','Reset session')} ${button('keep','Keep session')}</div>`:''}
    ${probe?`<div class="fx-callout" role="status">${esc(probe)}</div>`:''}
    ${alert?`<div class="fx-callout ${bad?'fx-error':''}" role="status">${esc(alert)}</div>`:''}
    <div class="fx-metrics">${metric('Available cash',cash(a.available),'Started with ₹1,00,000')}
     ${metric('Reserved cash',cash(a.reserved),a.open_orders+' working order'+(a.open_orders===1?'':'s'))}
     ${metric(t.symbol+' holdings',(pos?.qty||0)+' shares',cash(pos?.cost||0)+' cost')}
     ${metric('Ledger',s.integrity.ok?'<span class="up">Balanced</span>':'<span class="down">Check entries</span>','Next IN '+s.incoming+' · OUT '+s.outgoing)}</div>
    <section class="fx-risk"><div id="fx-risk" aria-live="polite">${riskBoard(s,s.risk)}</div>${markControls(s,active)}</section>
    <div class="fx-layout"><section>${orderTicket(s,active)}</section>
    <section><div class="row"><h2>${t.symbol} depth</h2><small>Simulated exchange</small></div>${depth(s.depth[t.symbol])}
    <div class="fx-helper">• Includes your shares. Prices follow a ₹0.05 tick.</div>
    ${online?`<div class="fx-grid"><label>External shares<input type="number" id="fx-flow" min="1" max="999999" step="1" value="${esc(t.flow)}"></label>
      <label>Flow side<select id="fx-flow-side">${options({1:'Buy',2:'Sell'},t.flowSide||'2')}</select></label></div>
      ${button('flow','Send simulated flow','fx-full',active?'':'disabled')}`:''}</section>
    <section><div class="row"><h2>FIX messages</h2><small>Latest first · UTC</small></div><div id="fx-tape" class="fx-tape">${tape(s.trace,selected)}</div>
     <div class="fx-helper">IN arrives at the broker. OUT returns to the client.</div></section></div>
    <section class="fx-orders"><div class="row"><h2>Order lifecycle</h2><small>${s.orders.length} order${s.orders.length===1?'':'s'}</small></div>${orderRows(s,active)}</section>
    ${lifecycle(s,active,edit)}
    ${audit(s,online,drill)}
    <section id="fx-inspect" ${message?'':'hidden'}>${message?reader(message):''}</section>
    <section><details><summary>Paper ledger · latest 20 postings</summary>${table(['ID','Memo','Debit','Credit','Amount'],s.journal.map(r=>[r.id,esc(r.memo),esc(r.debit),esc(r.credit),cash(r.amount)]))}</details></section>`
   root.querySelectorAll?.('.scroll table').forEach(grid=>{
    const headers=[...grid.querySelectorAll('th')].map(h=>h.textContent)
    grid.querySelectorAll('tbody tr').forEach(row=>{
     ;[...row.cells].forEach((cell,i)=>{cell.dataset.label=headers[i]})
    })
   })
   if(online){
    el('connection').textContent=stream
    el('stress').open=markOpen
    el('stress').ontoggle=()=>{markOpen=el('stress')?.open||false}
    if(el('symbol')){el('symbol').value=markSymbol;markValue()}
   }
  }

  async function send(action,extra={}){
   if(loading||!online)return
   loading=true;confirm=false;alert='';bad=false;probe=''
   root.setAttribute('data-mutating','')
   root.querySelectorAll('button,input,select').forEach(n=>n.disabled=true)
   try{
    if(action==='preview'){
     edit.error=''
     edit.preview=await request(api+'/preview',{session:state.session,expected:state.incoming,...extra},state.csrf)
    }else if(action==='copy-export'){
     const epoch=state.drop_copy.epoch,raw=[]
     do{
      const page=await request(api+'/drop-copy?epoch='+epoch+'&after='+raw.length)
      if(page.reset||page.epoch!==epoch||page.revision!==state.recovery.revision||!page.frames.length)throw Error('Session changed. Refresh before exporting.')
      raw.push(...page.frames)
     }while(raw.length<state.drop_copy.sequence)
     save('paper-drop-copy.fix',raw.join(''),'application/octet-stream')
    }else if(action==='recovery'){
     drill=null
     const r=await request(api+'/recovery',{},state.csrf)
     if(!r.ok||r.mode!=='paper'||r.transport!=='loopback')throw Error('Unexpected recovery result.')
     drill=r
    }else if(action==='probe'){
     const r=await request(api+'/probe',{},state.csrf)
     if(!r.ok||r.transport!=='loopback')throw Error('Unexpected TCP probe response.')
     probe='TCP test passed · '+r.fills.join(' + ')+' shares filled · '+r.cancelled+' cancelled · Independent loopback session. Current orders unchanged.'
    }else{
     state=action==='refresh'?await request(api):await request(api,{session:state.session,expected:state.incoming,action,...extra},state.csrf)
     edit=null
     selected=state.trace.length-1
     if(action!=='refresh')[alert,bad]=lastResult(state)
     if(action==='reset'||action==='logout'){ticket=blank();drill=null}
     if(!bad&&action!=='ping'&&action!=='probe')ticket.original=null
     if(state.replayed)alert='Retry already processed. Showing current state.'
     if(state.stage==='NEW')alert='Log on, send the default INFY buy, add 10 shares of sell flow, then cancel the balance.'
    }
   }catch(e){bad=true;alert=e.message||'Request failed. Refresh to check the latest state.';if(edit)edit.error=alert}
   finally{loading=false;root.removeAttribute('data-mutating');render()}
  }
  function markValue(){
   const row=state.risk.rows.find(x=>x.symbol===markSymbol)
   el('price').value=(row.mark/100).toFixed(2)
  }
  function adjustmentBody(){
   return {execution:edit.row.execution,reason:edit.reason,...(edit.action==='correct'?{qty:edit.qty,price:edit.price}:{})}
  }
  root.addEventListener('submit',e=>{
   e.preventDefault()
   if(e.target.id==='fx-mark')return send('mark',{symbol:markSymbol,price:Math.round(Number(el('price').value)*100)})
   if(e.target.id==='fx-adjust'&&edit&&!edit.preview&&!edit.stale){
    const f=e.target.elements
    if(edit.action==='correct'){edit.qty=Number(f.units.value);edit.price=Math.round(Number(f.rate.value)*100)}
    edit.reason=f.reason.value
    return send('preview',{action:edit.action,...adjustmentBody()})
   }
   if(loading||!online||state?.stage!=='ACTIVE'||e.target.id!=='fx-form')return
   const t=ticket
   const data={symbol:t.symbol,side:t.side,kind:t.kind,qty:Number(t.qty),tif:t.tif}
   if(t.kind==='2')data.price=Math.round(Number(t.price)*100)
   if(t.original)data.original=t.original
   send(t.original?'replace':'new',data)
  })
  root.addEventListener('input',e=>{
   const n=e.target
   if(n.name==='qty'||n.name==='price')ticket[n.name]=n.value
   if(n.id==='fx-flow')ticket.flow=n.value
  })
  root.addEventListener('change',e=>{
   const n=e.target
   if(n.id==='fx-flow-side'){ticket.flowSide=n.value;return}
   if(n.id==='fx-symbol'){markSymbol=n.value;return markValue()}
   if(!['symbol','side','tif','kind'].includes(n.name))return
   ticket[n.name]=n.value
   if(n.name==='symbol')ticket.price=(marks[n.value]/100).toFixed(2)
   if(ticket.kind==='1'&&ticket.tif==='1')ticket.tif='3'
   render()
  })
  root.addEventListener('click',e=>{
   const b=e.target.closest('button')
   if(!b||loading)return
   if(b.dataset.wire!==undefined){
    selected=Number(b.dataset.wire)
    el('inspect').innerHTML=reader(state.trace[selected])
    el('inspect').hidden=false
    root.querySelectorAll('[data-wire]').forEach(n=>{n.classList.toggle('active',n===b);n.setAttribute('aria-pressed',String(n===b))})
    el('inspect').scrollIntoView({block:'nearest'})
    return
   }
   const action=b.dataset.fx
   if(!action)return
   if(action==='step'&&!online)return preview(Number(b.dataset.step))
   if(action==='export')return save('paper-fix.json',JSON.stringify({mode:'paper',messages:state.trace},null,2),'application/json')
   if(!online)return
   if(action==='correct'||action==='bust'){
    const row=state.drop_copy.events.find(r=>r.execution===b.dataset.exec&&r.active)
    if(!row)return
    edit={row,action,qty:row.qty,price:row.price}
    render()
    el('adjust').scrollIntoView({block:'nearest'})
    return
   }
   if(action==='apply'&&edit?.preview)return send(edit.action,adjustmentBody())
   if(action==='dismiss'){const stale=edit?.stale;edit=null;return stale?send('refresh'):render()}
   if(action==='revise'){edit.preview=null;edit.error='';return render()}
   if(action==='clear-mark')return send('mark',{symbol:markSymbol,price:marks[markSymbol]})
   if(action==='keep'||action==='reset'){confirm=action==='reset';return render()}
   if(action==='confirm')return send('reset')
   if(action==='flow'){
    if(!el('flow').value||!el('flow').reportValidity())return
    return send('flow',{symbol:ticket.symbol,qty:Number(ticket.flow),side:ticket.flowSide||'2'})
   }
   if(action==='discard'){ticket=blank();return render()}
   if(action==='replace'){
    const o=state.orders.find(o=>o.client===b.dataset.client)
    ticket={...blank(),symbol:o.symbol,side:o.side,qty:o.qty,original:o.client,
     price:((o.price||marks[o.symbol])/100).toFixed(2),tif:({GTC:'1',IOC:'3',FOK:'4'})[o.tif]}
    render();el('form').elements.qty.focus()
    return
   }
   if(action==='cancel'||action==='status')return send(action,{original:b.dataset.client})
   send(action)
  })
  function preview(i){
   step=i;state=frames[i];selected=state.trace.length-1
   ;[alert,bad]=lastResult(state)
   render()
  }
  function status(value){
   stream=value
   if(el('connection'))el('connection').textContent=value
  }
  function shutdown(){
   clearTimeout(retry);clearTimeout(watchdog)
   if(socket){socket.onclose=socket.onmessage=null;socket.close();socket=null}
  }
  function connect(){
   if(!root.isConnected||!state||!window.WebSocket)return
   latest=null
   const url=new URL(accessDesk.prefix+'/ws/v1/fix',location.href)
   url.protocol=url.protocol==='https:'?'wss:':'ws:'
   const d=state.drop_copy
   url.searchParams.set('epoch',d.epoch);url.searchParams.set('after',d.sequence)
   const ws=socket=new WebSocket(url)
   ws.onopen=async()=>{
    try{
     const head=await request(api+'/revision')
     if(socket===ws&&head.instance!==state.recovery.instance)await changed()
    }catch{if(socket===ws)ws.close()}
   }
   const timeout=()=>{clearTimeout(watchdog);watchdog=setTimeout(()=>ws.close(),13000)}
   timeout()
   ws.onmessage=e=>{
    if(!root.isConnected)return shutdown()
    const page=JSON.parse(e.data)
    timeout()
    status('Live · WebSocket')
    if(page.heartbeat)return
    latest=page
    if(page.revision<state.recovery.revision||!page.risk)return
    if(page.revision!==state.recovery.revision||page.epoch!==state.drop_copy.epoch){
     el('risk').innerHTML=riskBoard(state,page.risk)
     status('Live · WebSocket')
     if(page.sequence===page.cursor)changed()
    }
   }
   ws.onclose=e=>{
    clearTimeout(watchdog)
    socket=null
    if(!root.isConnected)return
    status(e.code===1008?'Session unavailable':'Reconnecting · Polling')
    if(e.code!==1008)retry=setTimeout(connect,2500)
   }
  }
  function changed(){
   if(loading||!root.isConnected)return
   if(edit||confirm||ticket.original||root.querySelector('input:focus,select:focus')){
    el('sync').textContent='Session changed · Refresh before sending'
    if(edit&&!edit.stale){edit.stale=true;edit.error='Session changed. Dismiss this preview and refresh.';edit.preview=null;render()}
   }else return send('refresh')
  }
  async function sync(){
   if(!root.isConnected)return shutdown()
   if(!document.hidden&&state&&!loading&&!confirm){
    const previous=state
    try{
     const head=socket?.readyState===1&&latest?{revision:latest.revision,instance:state.recovery.instance}:await request(api+'/revision')
     if(!loading&&state===previous&&root.isConnected){
      if(head.revision>previous.recovery.revision||head.instance!==previous.recovery.instance)await changed()
      else el('sync').textContent='Checked on each fill'
     }
    }catch{if(el('sync'))el('sync').textContent='Sync paused · Retrying'}
   }
   if(root.isConnected)setTimeout(sync,2000)
  }
  if(online){
   await send('refresh')
   connect()
   if(root.isConnected)setTimeout(sync,2000)
  }else preview(step)
 }
 return {view,start,tape,fields,lastResult,reader,frames,audit,riskBoard,lifecycle}
})()
