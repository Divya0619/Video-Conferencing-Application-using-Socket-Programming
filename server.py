# server.py
import socket
import threading
import pickle
import cv2
import numpy as np
import time
import os
import struct

# Config 
VIDEO_PORT = 5020
AUDIO_PORT = 6000
VIDEO_BUFFER_SIZE = 65535
AUDIO_CHUNK = 1024
AUDIO_CHUNK_SIZE = AUDIO_CHUNK * 2

clients_video = {}  # {client_id: (ip, port, last_seen, username)}
clients_audio = set()
latest_audio = {}
clients_lock = threading.Lock()

CLIENT_TIMEOUT = 10.0  # seconds

# Chat Server (TCP)
CHAT_PORT = 6800
chat_clients = set()

# File Transfer
FILE_PORT = 7000
FILE_DIR = "received_files"
os.makedirs(FILE_DIR, exist_ok=True)

tcp_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
tcp_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
tcp_server.bind(('', FILE_PORT))
tcp_server.listen(5)

connected_clients = []

# Screen Sharing 
SCREEN_PORT = 7100
current_presenter = None
screen_viewers = []
latest_screen_frame = None
presenter_lock = threading.Lock()

# Heartbeat 
HEARTBEAT_PORT = 7200

# Video Broadcasting 
video_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
video_sock.bind(('', VIDEO_PORT))

def handle_video():
    print(f"[VIDEO] Server listening on port {VIDEO_PORT}")
    while True:
        try:
            data, addr = video_sock.recvfrom(VIDEO_BUFFER_SIZE)
            
            try:
                obj = pickle.loads(data)
                
                # Check if it's a disconnect message
                if isinstance(obj, tuple) and len(obj) == 3 and obj[0] == "DISCONNECT":
                    _, client_id, username = obj
                    print(f"[VIDEO] Client {username} ({client_id}) disconnected")
                    
                    with clients_lock:
                        if client_id in clients_video:
                            del clients_video[client_id]
                    
                    broadcast_chat_message(f"{username} left the conference")
                    continue
                
                # Regular video packet
                client_id, compressed = obj
                current_time = time.time()
                
                with clients_lock:
                    if client_id not in clients_video:
                        # New client
                        username = f"User-{client_id[:4]}"
                        clients_video[client_id] = (addr[0], addr[1], current_time, username)
                        print(f"[VIDEO] New client connected: {client_id} from {addr}")
                    else:
                        # Update last seen
                        ip, port, _, username = clients_video[client_id]
                        clients_video[client_id] = (ip, port, current_time, username)
                
                # Broadcast to all other clients
                with clients_lock:
                    for cid, (ip, port, _, _) in clients_video.items():
                        if cid != client_id:
                            try:
                                video_sock.sendto(data, (ip, port))
                            except:
                                continue
            except:
                continue
        except:
            continue

def check_client_timeouts():
    """Remove clients that haven't sent data recently"""
    while True:
        time.sleep(2)
        current_time = time.time()
        disconnected = []
        
        with clients_lock:
            for client_id, (ip, port, last_seen, username) in list(clients_video.items()):
                if current_time - last_seen > CLIENT_TIMEOUT:
                    disconnected.append((client_id, username))
                    del clients_video[client_id]
        
        for client_id, username in disconnected:
            print(f"[TIMEOUT] Client {username} ({client_id}) timed out")
            broadcast_chat_message(f"{username} disconnected (timeout)")

# Heartbeat Handler 
heartbeat_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
heartbeat_sock.bind(('', HEARTBEAT_PORT))

def handle_heartbeat():
    print(f"[HEARTBEAT] Server listening on port {HEARTBEAT_PORT}")
    while True:
        try:
            data, addr = heartbeat_sock.recvfrom(1024)
            msg_type, client_id, username = pickle.loads(data)
            
            if msg_type == "HEARTBEAT":
                current_time = time.time()
                with clients_lock:
                    if client_id in clients_video:
                        ip, port, _, _ = clients_video[client_id]
                        clients_video[client_id] = (ip, port, current_time, username)
        except Exception as e:
            continue

# Audio Receiving & Mixing 
audio_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
audio_sock.bind(('', AUDIO_PORT))

def receive_audio():
    print(f"[AUDIO] Server listening on port {AUDIO_PORT}")
    while True:
        try:
            data, addr = audio_sock.recvfrom(AUDIO_CHUNK_SIZE + 1024)
            client_id, audio_chunk, client_recv_port = pickle.loads(data)

            client_ip = addr[0]
            client_full_addr = (client_ip, client_recv_port)

            clients_audio.add(client_full_addr)
            latest_audio[client_full_addr] = audio_chunk
        except Exception as e:
            continue

def mix_and_broadcast_audio():
    while True:
        if not latest_audio:
            time.sleep(0.01)
            continue

        chunks = []
        for chunk in latest_audio.values():
            arr = np.frombuffer(chunk, dtype=np.int16)
            if len(arr) < AUDIO_CHUNK:
                arr = np.pad(arr, (0, AUDIO_CHUNK - len(arr)), 'constant')
            elif len(arr) > AUDIO_CHUNK:
                arr = arr[:AUDIO_CHUNK]
            chunks.append(arr)

        if not chunks:
            continue

        mixed = np.sum(chunks, axis=0)
        mixed = np.clip(mixed, -32768, 32767).astype(np.int16)

        for c in list(clients_audio):
            try:
                others = [np.frombuffer(chk, dtype=np.int16)
                          for a, chk in latest_audio.items() if a != c]

                if not others:
                    continue

                mix_excl = np.sum(others, axis=0)
                mix_excl = np.clip(mix_excl, -32768, 32767).astype(np.int16)
                audio_sock.sendto(mix_excl.tobytes(), c)
            except Exception:
                continue

        time.sleep(0.01)

def handle_chat_client(conn, addr):
    print(f"[CHAT] {addr} connected")
    chat_clients.add(conn)
    try:
        while True:
            data = conn.recv(4096)
            if not data:
                break
            for c in list(chat_clients):
                if c != conn:
                    try:
                        c.sendall(data)
                    except:
                        chat_clients.discard(c)
    except:
        pass
    finally:
        chat_clients.discard(conn)
        conn.close()
        print(f"[CHAT] {addr} disconnected")

def chat_server():
    chat_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    chat_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    chat_sock.bind(('', CHAT_PORT))
    chat_sock.listen(5)
    print(f"[CHAT] Server listening on port {CHAT_PORT}")
    while True:
        try:
            conn, addr = chat_sock.accept()
            threading.Thread(target=handle_chat_client, args=(conn, addr), daemon=True).start()
        except Exception as e:
            print(f"[CHAT] accept error: {e}")
            time.sleep(0.1)

# File Transfer (TCP) 
def handle_file_client(sock, addr):
    print(f"[FILE] Connected from {addr}")
    connected_clients.append((sock, addr))
    try:
        while True:
            try:
                header_raw = sock.recv(1024)
            except Exception:
                break

            if not header_raw:
                break

            try:
                header = header_raw.decode()
            except Exception:
                continue

            if header.startswith("FILE_SEND"):
                try:
                    _, filename, filesize = header.strip().split(":")
                    filesize = int(filesize)
                except Exception as e:
                    print(f"[FILE] Bad FILE_SEND header from {addr}: {e}")
                    continue

                filepath = os.path.join(FILE_DIR, filename)
                print(f"[FILE] Receiving {filename} ({filesize} bytes)")

                with open(filepath, "wb") as f:
                    received = 0
                    while received < filesize:
                        try:
                            data = sock.recv(4096)
                        except Exception:
                            data = None
                        if not data:
                            break
                        f.write(data)
                        received += len(data)

                print(f"[FILE] Received {filename}, notifying clients...")
                notify_clients(filename, filesize)

            elif header.startswith("FILE_REQUEST"):
                _, filename = header.strip().split(":")
                filepath = os.path.join(FILE_DIR, filename)
                if not os.path.exists(filepath):
                    print(f"[WARN] Requested file not found: {filename}")
                    sock.sendall(b"ERROR: File not found")
                    sock.close()
                    return

                filesize = os.path.getsize(filepath)
                print(f"[SEND] Sending '{filename}' ({filesize} bytes) to {addr}")
                try:
                    with open(filepath, "rb") as f:
                        while True:
                            chunk = f.read(4096)
                            if not chunk:
                                break
                            sock.sendall(chunk)
                    print(f"[SEND] File '{filename}' sent successfully to {addr}")
                except Exception as e:
                    print(f"[ERROR] Sending file failed: {e}")
                finally:
                    sock.close()

    except Exception as e:
        print(f"[FILE ERROR] {e}")
    finally:
        try:
            sock.close()
        except:
            pass
        try:
            connected_clients.remove((sock, addr))
        except ValueError:
            pass

def broadcast_chat_message(message):
    """Send a system chat message to all connected chat clients."""
    data = f"[SYSTEM] {message}".encode()
    for c in list(chat_clients):
        try:
            c.sendall(data)
        except:
            chat_clients.discard(c)

def notify_clients(filename, filesize):
    msg = f"FILE_NOTIFY:{filename}:{filesize}"
    for c, a in list(connected_clients):
        try:
            c.sendall(msg.encode())
        except:
            try:
                connected_clients.remove((c, a))
            except ValueError:
                pass
            continue
    chat_msg = f"[SERVER NOTICE] 📁 New file available: {filename} ({filesize} bytes)"
    broadcast_chat_message(chat_msg)

def file_server_thread():
    print(f"[FILE] TCP Server listening on port {FILE_PORT}")
    while True:
        try:
            client_sock, client_addr = tcp_server.accept()
            threading.Thread(target=handle_file_client, args=(client_sock, client_addr), daemon=True).start()
        except Exception as e:
            print(f"[FILE] accept error: {e}")
            time.sleep(0.1)

# Screen Sharing Server 
def handle_screen_share_client(sock, addr):
    """Handle a screen sharing client (presenter or viewer)"""
    global current_presenter, latest_screen_frame
    
    try:
        command = sock.recv(1024).decode()
        
        if command.startswith("START_SHARE"):
            _, username, client_id = command.split(":")
            
            with presenter_lock:
                if current_presenter is not None:
                    sock.sendall(b"BUSY")
                    sock.close()
                    print(f"[SCREEN] {username} tried to present but {current_presenter[1]} is already presenting")
                    return
                
                current_presenter = (client_id, username, sock)
                sock.sendall(b"OK")
                print(f"[SCREEN] 🎥 {username} started presenting")
                
                notify_msg = (1).to_bytes(4, 'big') + username.encode()
                for viewer in screen_viewers[:]:
                    try:
                        viewer.sendall(notify_msg)
                    except:
                        screen_viewers.remove(viewer)
                
                broadcast_chat_message(f"🎥 {username} started screen sharing")
            
            try:
                while True:
                    size_data = recv_exact(sock, 4)
                    if not size_data:
                        break
                    
                    size = int.from_bytes(size_data, 'big')
                    
                    frame_data = recv_exact(sock, size)
                    if not frame_data:
                        break
                    
                    latest_screen_frame = (size_data + frame_data)
                    
                    for viewer in screen_viewers[:]:
                        try:
                            viewer.sendall(size_data + frame_data)
                        except:
                            screen_viewers.remove(viewer)
                    
            except Exception as e:
                print(f"[SCREEN] Presenter error: {e}")
            finally:
                with presenter_lock:
                    if current_presenter and current_presenter[0] == client_id:
                        print(f"[SCREEN] 🛑 {username} stopped presenting")
                        current_presenter = None
                        latest_screen_frame = None
                        
                        for viewer in screen_viewers[:]:
                            try:
                                viewer.sendall((0).to_bytes(4, 'big'))
                            except:
                                screen_viewers.remove(viewer)
                        
                        broadcast_chat_message(f"🛑 {username} stopped screen sharing")
        
        elif command.startswith("RECEIVE"):
            _, client_id = command.split(":")
            screen_viewers.append(sock)
            print(f"[SCREEN] 👀 Viewer {client_id} connected (total viewers: {len(screen_viewers)})")
            
            with presenter_lock:
                if current_presenter:
                    presenter_name = current_presenter[1]
                    notify_msg = (1).to_bytes(4, 'big') + presenter_name.encode()
                    sock.sendall(notify_msg)
                else:
                    sock.sendall((0).to_bytes(4, 'big'))
            
            try:
                while True:
                    time.sleep(0.1)
                    
            except Exception as e:
                print(f"[SCREEN] Viewer error: {e}")
            finally:
                if sock in screen_viewers:
                    screen_viewers.remove(sock)
                print(f"[SCREEN] 👋 Viewer {client_id} disconnected")
        
    except Exception as e:
        print(f"[SCREEN] Client error: {e}")
    finally:
        try:
            sock.close()
        except:
            pass

def recv_exact(sock, size):
    """Receive exact number of bytes"""
    data = b''
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            return None
        data += chunk
    return data

def screen_share_server():
    """Screen sharing TCP server"""
    screen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    screen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    screen_sock.bind(('', SCREEN_PORT))
    screen_sock.listen(10)
    print(f"[SCREEN] Server listening on port {SCREEN_PORT}")
    
    while True:
        try:
            conn, addr = screen_sock.accept()
            threading.Thread(target=handle_screen_share_client, args=(conn, addr), daemon=True).start()
        except Exception as e:
            print(f"[SCREEN] accept error: {e}")
            time.sleep(0.1)

# Start Server Threads 
threading.Thread(target=handle_video, daemon=True).start()
threading.Thread(target=receive_audio, daemon=True).start()
threading.Thread(target=mix_and_broadcast_audio, daemon=True).start()
threading.Thread(target=chat_server, daemon=True).start()
threading.Thread(target=file_server_thread, daemon=True).start()
threading.Thread(target=screen_share_server, daemon=True).start()
threading.Thread(target=handle_heartbeat, daemon=True).start()
threading.Thread(target=check_client_timeouts, daemon=True).start()

print("=" * 60)
print("UDP Video + Audio + Screen Share Server Running")
print("=" * 60)
print(f"Video Port: {VIDEO_PORT}")
print(f"Audio Port: {AUDIO_PORT}")
print(f"Chat Port: {CHAT_PORT}")
print(f"File Port: {FILE_PORT}")
print(f"Screen Share Port: {SCREEN_PORT}")
print(f"Heartbeat Port: {HEARTBEAT_PORT}")
print("=" * 60)

while True:
    try:
        time.sleep(1)
    except KeyboardInterrupt:
        print("\nServer stopped")
        break