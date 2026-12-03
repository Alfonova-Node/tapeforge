module counter4(
  input clk, input en, input rst,
  output q0, output q1
);
  wire d0, d1, nq0;
  not n0(nq0, q0);
  and a0(d0, nq0, en);
  dff f0(q0, d0);          // bit 0 toggles when enabled
  xor x1(d1, q0, q1);
  and a1(d1g, d1, en);
  dff f1(q1, d1g);         // bit 1 toggles when q0=1 and enabled
endmodule
