#pragma once

#include <exception>
#include <string>

class SocketException : public std::exception {
 public:
  SocketException(const std::string &message, bool inclSysMsg = false) throw();
  ~SocketException() throw();
  const char *what() const throw();

 private:
  std::string userMessage;
};

class Socket {
 public:
  ~Socket();
  std::string getLocalAddress() noexcept(false);
  unsigned short getLocalPort() const noexcept(false);
  void setLocalPort(unsigned short localPort) noexcept(false);
  void setLocalAddressAndPort(const std::string &localAddress, unsigned short localPort = 0) noexcept(false);
  static void cleanUp() noexcept(false);
  static unsigned short resolveService(const std::string &service, const std::string &protocol = "tcp");

 private:
  Socket(const Socket &sock);
  void operator=(const Socket &sock);

 protected:
  int sockDesc;
  Socket(int type, int protocol) noexcept(false);
  Socket(int sockDesc);
};

class CommunicatingSocket : public Socket {
 public:
  void connect(const std::string &foreignAddress, unsigned short foreignPort) noexcept(false);
  void send(const void *buffer, int bufferLen) noexcept(false);
  int recv(void *buffer, int bufferLen) noexcept(false);
  std::string getForeignAddress() noexcept(false);
  unsigned short getForeignPort() noexcept(false);

 protected:
  CommunicatingSocket(int type, int protocol) noexcept(false);
  CommunicatingSocket(int newConnSD);
};

class TCPSocket : public CommunicatingSocket {
 public:
  TCPSocket() noexcept(false);
  TCPSocket(const std::string &foreignAddress, unsigned short foreignPort) noexcept(false);
  explicit TCPSocket(int newConnSD);
};

class TCPServerSocket : public Socket {
 public:
  TCPServerSocket(unsigned short localPort, int queueLen = 5) noexcept(false);
  TCPServerSocket(const std::string &localAddress, unsigned short localPort, int queueLen = 5) noexcept(false);
  TCPSocket *accept() noexcept(false);

 private:
  void setListen(int queueLen) noexcept(false);
};

class UDPSocket : public CommunicatingSocket {
 public:
  UDPSocket() noexcept(false);
  UDPSocket(unsigned short localPort) noexcept(false);
  UDPSocket(const std::string &localAddress, unsigned short localPort) noexcept(false);
  void disconnect() noexcept(false);
  void sendTo(const void *buffer, size_t bufferLen, const std::string &foreignAddress,
              unsigned short foreignPort) noexcept(false);
  int recvFrom(void *buffer, size_t bufferLen, std::string &sourceAddress, unsigned short &sourcePort) noexcept(false);
  void setMulticastTTL(unsigned char multicastTTL) noexcept(false);
  void joinGroup(const std::string &multicastGroup) noexcept(false);
  void leaveGroup(const std::string &multicastGroup) noexcept(false);

 private:
  void setBroadcast();
};
