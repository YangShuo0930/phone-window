// This computer as a Bluetooth mouse for the iPhone: with AssistiveTouch on, iOS turns it into a finger,
// also while the camera runs, when the usual way of touching is closed. Only what Windows brings along is used.
// The idea and the order of the steps: github.com/Asherevildead/iphone-ble-mouse-windows (MIT).
//
// stdin:   "x y b"   x and y 0..32767 over the upright screen, b 1 = finger down
//          "show"    lets a new phone find this computer for ten minutes;   end of input = stop
// stdout:  "advertising yes|no", "phone 1" / "phone 0" (a phone listens or not), "trouble ..."
using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using Windows.Devices.Bluetooth;
using Windows.Devices.Bluetooth.GenericAttributeProfile;
using Windows.Foundation;
using Windows.Security.Cryptography;
using Windows.Storage.Streams;

static class PhoneFinger
{
    static GattServiceProvider provider;
    static GattLocalCharacteristic report;
    static readonly List<byte[]> waiting = new List<byte[]>();
    static readonly object door = new object();
    static readonly List<object> kept = new List<object>();
    static Timer hide;
    static bool shown;

    // one absolute mouse, report 1 = [buttons, x low, x high, y low, y high]
    static readonly byte[] Map = {
        0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x85, 0x01, 0x09, 0x01, 0xA1, 0x00,
        0x05, 0x09, 0x19, 0x01, 0x29, 0x03, 0x15, 0x00, 0x25, 0x01, 0x95, 0x03, 0x75, 0x01, 0x81, 0x02, 0x95, 0x01, 0x75, 0x05, 0x81, 0x03,
        0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x15, 0x00, 0x26, 0xFF, 0x7F, 0x75, 0x10, 0x95, 0x02, 0x81, 0x02, 0xC0, 0xC0 };

    static void Say(string words) { lock (kept) { Console.Out.WriteLine(words); Console.Out.Flush(); } }

    static Guid Id(int n) { return new Guid(string.Format("0000{0:x4}-0000-1000-8000-00805f9b34fb", n)); }

    static IBuffer Pack(byte[] b) { return CryptographicBuffer.CreateFromByteArray(b); }

    static T Get<T>(IAsyncOperation<T> work)
    {
        var done = new ManualResetEventSlim();
        work.Completed = (w, s) => done.Set();
        if (!done.Wait(8000)) throw new TimeoutException("Windows does not answer");
        return work.GetResults();
    }

    static GattLocalCharacteristic Add(int id, GattCharacteristicProperties can, byte[] value, bool safe)
    {
        var how = new GattLocalCharacteristicParameters();
        how.CharacteristicProperties = can;
        how.ReadProtectionLevel = how.WriteProtectionLevel = safe ? GattProtectionLevel.EncryptionRequired : GattProtectionLevel.Plain;
        if (value != null) how.StaticValue = Pack(value);
        var made = Get(provider.Service.CreateCharacteristicAsync(Id(id), how));
        if (made.Error != BluetoothError.Success) throw new Exception("part " + id.ToString("x") + ": " + made.Error);
        return made.Characteristic;
    }

    static void TakeWrites(GattLocalCharacteristic part)
    {
        TypedEventHandler<GattLocalCharacteristic, GattWriteRequestedEventArgs> f = (sender, e) =>
        {
            var hold = e.GetDeferral();
            try { var r = Get(e.GetRequestAsync()); if (r != null && r.Option == GattWriteOption.WriteWithResponse) r.Respond(); }
            catch (Exception) { }
            finally { hold.Complete(); }
        };
        kept.Add(f);
        part.WriteRequested += f;
    }

    // Keep advertising while the phone is connected: Windows takes the mouse away with StopAdvertising, and then
    // the phone still counts as listening but no touch arrives.
    static void Advertise(bool visible)
    {
        lock (door)
        {
            try { provider.StopAdvertising(); } catch (Exception) { }
            for (int turn = 0; turn < 3; turn++)
            {
                var how = new GattServiceProviderAdvertisingParameters();
                how.IsConnectable = true;
                how.IsDiscoverable = visible;
                provider.StartAdvertising(how);
                for (int i = 0; i < 30; i++)
                {
                    var now = provider.AdvertisementStatus;
                    if (now == GattServiceProviderAdvertisementStatus.Started || now == GattServiceProviderAdvertisementStatus.StartedWithoutAllAdvertisementData)
                    {
                        shown = visible;
                        Say("advertising " + (visible ? "yes" : "no"));
                        return;
                    }
                    if (now == GattServiceProviderAdvertisementStatus.Aborted) break;
                    Thread.Sleep(100);
                }
                try { provider.StopAdvertising(); } catch (Exception) { }
                Thread.Sleep(700);
            }
            Say("trouble advertising " + provider.AdvertisementStatus);
        }
    }

    static void Safely(Action f)
    {
        ThreadPool.QueueUserWorkItem(x => { try { f(); } catch (Exception e) { Say("trouble " + e.Message); } });
    }

    static void Show()  // ten minutes, then only phones that know this computer already
    {
        if (hide != null) hide.Dispose();
        hide = new Timer(x => Safely(() => Advertise(false)), null, 600000, Timeout.Infinite);
        if (!shown) Advertise(true);
    }

    static void Heard()
    {
        var phones = report.SubscribedClients;
        Say("phone " + phones.Count);
        if (phones.Count == 0) return;
        var phone = Get(BluetoothLEDevice.FromIdAsync(phones[0].Session.DeviceId.Id));
        kept.Add(phone);
        Say("name " + phone.Name);
        phone.RequestPreferredConnectionParameters(BluetoothLEPreferredConnectionParameters.ThroughputOptimized);
        Thread.Sleep(1000);
        Say(string.Format("every {0:0.0} ms", phone.GetConnectionParameters().ConnectionInterval * 1.25));
    }

    static void Send()
    {
        while (true)
        {
            byte[] next;
            lock (waiting)
            {
                while (waiting.Count == 0) Monitor.Wait(waiting);
                next = waiting[0];
                waiting.RemoveAt(0);
            }
            for (int turn = 0; turn < 4; turn++)  // a press or a release must arrive
            {
                try
                {
                    if (report.SubscribedClients.Count > 0) Get(report.NotifyValueAsync(Pack(next)));
                    if (turn > 0) Say("again " + turn);
                    break;
                }
                catch (Exception e) { if (turn == 3) Say("trouble send " + e.Message); Thread.Sleep(8); }
            }
        }
    }

    static void Start(bool visible)
    {
        var made = Get(GattServiceProvider.CreateAsync(Id(0x1812)));
        if (made.Error != BluetoothError.Success) throw new Exception("mouse: " + made.Error);
        provider = made.ServiceProvider;
        Add(0x2A4B, GattCharacteristicProperties.Read, Map, true);
        Add(0x2A4A, GattCharacteristicProperties.Read, new byte[] { 0x11, 0x01, 0x00, 0x02 }, false);
        TakeWrites(Add(0x2A4C, GattCharacteristicProperties.WriteWithoutResponse, null, false));
        var mode = Add(0x2A4E, GattCharacteristicProperties.Read | GattCharacteristicProperties.WriteWithoutResponse, null, false);
        TypedEventHandler<GattLocalCharacteristic, GattReadRequestedEventArgs> asked = (sender, e) =>
        {
            var hold = e.GetDeferral();
            try { var r = Get(e.GetRequestAsync()); if (r != null) r.RespondWithValue(Pack(new byte[] { 1 })); }
            catch (Exception) { }
            finally { hold.Complete(); }
        };
        kept.Add(asked);
        mode.ReadRequested += asked;
        TakeWrites(mode);
        report = Add(0x2A4D, GattCharacteristicProperties.Read | GattCharacteristicProperties.Notify, new byte[] { 0, 0, 0x40, 0, 0x40 }, true);
        var which = new GattLocalDescriptorParameters();
        which.StaticValue = Pack(new byte[] { 1, 1 });
        which.ReadProtectionLevel = GattProtectionLevel.Plain;
        var note = Get(report.CreateDescriptorAsync(Id(0x2908), which));
        if (note.Error != BluetoothError.Success) throw new Exception("report number: " + note.Error);
        TypedEventHandler<GattLocalCharacteristic, object> heard = (sender, e) => Safely(Heard);
        kept.Add(heard);
        report.SubscribedClientsChanged += heard;
        TypedEventHandler<GattServiceProvider, GattServiceProviderAdvertisementStatusChangedEventArgs> state = (sender, e) => Say("state " + e.Status + " " + e.Error);
        kept.Add(state);
        provider.AdvertisementStatusChanged += state;
        Safely(() => { if (visible) Show(); else Advertise(false); });
    }

    static int Main(string[] args)
    {
        Console.SetOut(new System.IO.StreamWriter(Console.OpenStandardOutput(), new System.Text.UTF8Encoding(false)));  // there is no console window, so Console.OutputEncoding would fail
        try { Start(args.Contains("show")); }
        catch (Exception e) { Say("trouble " + e.Message); return 1; }
        var sender = new Thread(Send);
        sender.IsBackground = true;
        sender.Priority = ThreadPriority.AboveNormal;
        sender.Start();
        string line;
        while ((line = Console.In.ReadLine()) != null)
        {
            if (line == "show") { Safely(Show); continue; }
            var p = line.Split(' ');
            int x, y, b;
            if (p.Length != 3 || !int.TryParse(p[0], out x) || !int.TryParse(p[1], out y) || !int.TryParse(p[2], out b)) continue;
            x = Math.Max(0, Math.Min(32767, x));
            y = Math.Max(0, Math.Min(32767, y));
            var r = new byte[] { (byte)(b & 1), (byte)x, (byte)(x >> 8), (byte)y, (byte)(y >> 8) };
            lock (waiting)
            {   // slower than the mouse: only the newest place counts, but never lose a press or a release
                int n = waiting.Count;
                if (n > 1 && waiting[n - 1][0] == r[0] && waiting[n - 2][0] == r[0]) waiting[n - 1] = r;
                else waiting.Add(r);
                Monitor.Pulse(waiting);
            }
        }
        try { provider.StopAdvertising(); } catch (Exception) { }
        return 0;
    }
}
